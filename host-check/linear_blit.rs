// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compiled only in a disposable host-test checkout with the host-mock feature.
// Mirror linear blit effects on owned mock memory after the mock accepts a
// submission. No PM4 execution, CPU pointer dereference or device I/O.
use native_metal_schema::{CommandOpcode, ImageLayout, NmBufferTextureCopyPayload};
use std::mem::size_of;

#[derive(Debug, Clone, Copy)]
pub struct LinearBlit {
    src: u64,
    dst: u64,
    src_pitch: u64,
    dst_pitch: u64,
    bytes: u64,
    rows: u64,
}

fn block_copy(
    cp: NmBufferTextureCopyPayload,
    upload: bool,
) -> Option<LinearBlit> {
    if cp.tex_layout != ImageLayout::Linear as u16 || cp.flags != 0 {
        return None;
    }
    let bw = metal_plan::block_width(cp.pixel_format);
    let bh = metal_plan::block_height(cp.pixel_format);
    let bs = u64::from(metal_plan::block_size_bytes(cp.pixel_format));
    if bw == 0 || bh == 0 || bs == 0 || cp.copy_width == 0 || cp.copy_height == 0
        || cp.origin_x % bw != 0 || cp.origin_y % bh != 0
        || cp.origin_x.checked_add(cp.copy_width)? > cp.tex_width
        || cp.origin_y.checked_add(cp.copy_height)? > cp.tex_height
    {
        return None;
    }
    let tx = u64::from(cp.origin_x / bw).checked_mul(bs)?;
    let ty = u64::from(cp.origin_y / bh);
    let tp = u64::from(cp.tex_bytes_per_row);
    let bp = u64::from(cp.buf_bytes_per_row);
    let bytes = u64::from(cp.copy_width.div_ceil(bw)).checked_mul(bs)?;
    let rows = u64::from(cp.copy_height.div_ceil(bh));
    let offset = ty.checked_mul(tp)?.checked_add(tx)?;
    let end = offset.checked_add((rows - 1).checked_mul(tp)?)?.checked_add(bytes)?;
    if tp < tx.checked_add(bytes)? || bp < bytes || end > cp.tex_size_bytes {
        return None;
    }
    let tex = cp.tex_va.checked_add(offset)?;
    let (src, dst, src_pitch, dst_pitch) = if upload {
        (cp.buf_va, tex, bp, tp)
    } else {
        (tex, cp.buf_va, tp, bp)
    };
    Some(LinearBlit { src, dst, src_pitch, dst_pitch, bytes, rows })
}

pub fn collect(v: &metal_plan::PreparedVecs) -> Vec<LinearBlit> {
    let mut result = Vec::new();
    for cmd in &v.commands {
        if cmd.opcode == CommandOpcode::BlitCopyBuffer as u16 {
            let [src, dst, bytes, _, _] = cmd.inline_args;
            if bytes > 0 {
                result.push(LinearBlit { src, dst, bytes, src_pitch: bytes, dst_pitch: bytes, rows: 1 });
            }
            continue;
        }
        let upload = cmd.opcode == CommandOpcode::BlitCopyBufferToTexture as u16;
        if !upload && cmd.opcode != CommandOpcode::BlitCopyTextureToBuffer as u16 {
            continue;
        }
        let off = cmd.payload_offset as usize;
        let n = size_of::<NmBufferTextureCopyPayload>();
        if cmd.payload_bytes as usize != n || off > v.payload.len() || n > v.payload.len() - off {
            continue;
        }
        // The schema is repr(C), made exclusively of integer fields; the
        // serializer emits native byte order. Read a value, never a borrowed cast.
        let cp = unsafe { v.payload[off..off + n].as_ptr().cast::<NmBufferTextureCopyPayload>().read_unaligned() };
        if let Some(rect) = block_copy(cp, upload) {
            result.push(rect);
        }
    }
    result
}

impl super::MockXnuTransport {
    // Host imports, unmapped objects, read-only destinations and non-linear
    // formats retain the original metadata-only mock semantics.
    fn linear_span(&self, va: u64, pitch: u64, bytes: u64, rows: u64, write: bool)
        -> Option<(u64, usize)>
    {
        if bytes == 0 || rows == 0 || pitch < bytes {
            return None;
        }
        let span = (rows - 1).checked_mul(pitch)?.checked_add(bytes)?;
        let perm = if write { crate::abi::map_perm::WRITE } else { crate::abi::map_perm::READ };
        self.bos.iter().find_map(|(&key, bo)| {
            let off = va.checked_sub(bo.iova?)?;
            if bo.imported_ptr.is_some() || bo.mapped_permissions & perm == 0
                || (write && bo.host_read_only)
                || off.checked_add(span)? > bo.backing.len().min(bo.bytes) as u64
            {
                return None;
            }
            Some((key, off as usize))
        })
    }

    pub fn replay_linear_blits(&mut self, blits: &[LinearBlit]) {
        for b in blits {
            let Some((s, so)) = self.linear_span(b.src, b.src_pitch, b.bytes, b.rows, false) else { continue };
            let Some((d, dst)) = self.linear_span(b.dst, b.dst_pitch, b.bytes, b.rows, true) else { continue };
            let n = b.bytes as usize;
            // Snapshot each source rectangle, including self-copies, before
            // modifying it. Ordering between commands is preserved.
            let mut data = Vec::with_capacity(n * b.rows as usize);
            for i in 0..b.rows as usize {
                let start = so + i * b.src_pitch as usize;
                data.extend_from_slice(&self.bos[&s].backing[start..start + n]);
            }
            let bo = self.bos.get_mut(&d).expect("mock BO just resolved");
            for (i, row) in data.chunks_exact(n).enumerate() {
                let start = dst + i * b.dst_pitch as usize;
                bo.backing[start..start + n].copy_from_slice(row);
            }
        }
    }
}
