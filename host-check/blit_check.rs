// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host regression through the unmodified public FFI. The stages match the
// 32 x 16 BC7 and the partial-block, padded-row Objective-C++ test cases.
use super::*;
use std::ptr::null_mut;

fn resource(dev: *mut NmV2Device, texture: bool) -> NmV2ResourceInfo {
    let mut r = NmV2ResourceInfo::default();
    let (kind, format, w, h, stride) = if texture {
        (ResourceKind::Texture2D, PixelFormat::Bc7RgbaUnorm, 32, 16, 128)
    } else {
        (ResourceKind::Buffer, PixelFormat::None, 4096, 1, 4096)
    };
    assert_eq!(nm_v2_resource_alloc(dev, kind as u16, 4096, 4096, format as u16, w, h, stride, 0, &mut r), NM_V2_OK);
    assert!(!r.cpu_ptr.is_null() && r.size_bytes >= 4096);
    r
}

fn copy(b: *mut NmV2CommandBatch, s: &NmV2ResourceInfo, from: u64, d: &NmV2ResourceInfo, to: u64, count: u64) {
    assert_eq!(nm_v2_batch_blit_copy_buffer(b, s.token_id, s.token_generation, s.token_kind, s.token_flags, from,
        d.token_id, d.token_generation, d.token_kind, d.token_flags, to, count), NM_V2_OK);
}
fn upload(b: *mut NmV2CommandBatch, s: &NmV2ResourceInfo, from: u64, pitch: u32,
          d: &NmV2ResourceInfo, x: u32, y: u32, w: u32, h: u32) {
    assert_eq!(nm_v2_batch_blit_copy_buffer_to_texture(b, s.token_id, s.token_generation, s.token_kind,
        s.token_flags, from, pitch, d.token_id, d.token_generation, d.token_kind, d.token_flags,
        0, 32, 16, 128, x, y, w, h), NM_V2_OK);
}

fn scenario(partial: bool, reject: bool, aligned: bool) {
    let mut dev = null_mut();
    assert_eq!(nm_v2_device_create(0, &mut dev), NM_V2_OK);
    let up = resource(dev,false);
    let down = resource(dev,false);
    let a = resource(dev,true);
    let t = resource(dev,true);
    let mut b = null_mut();
    assert_eq!(nm_v2_batch_create(dev, &mut b), NM_V2_OK);
    let mut input = vec![0xa5u8;4096];
    let mut expected = vec![0xccu8;4096];
    let mut rect = vec![0u8;4096];
    let base = if aligned {0} else {1};
    let byte_count = if partial {128} else {512};
    for i in 0..byte_count { input[base+i] = ((i * 7 + 3) & 255) as u8; }
    // All pointers below are live, exclusive mock mappings from resource().
    unsafe {
        std::ptr::copy_nonoverlapping(input.as_ptr(), up.cpu_ptr.cast::<u8>(), input.len());
        std::ptr::write_bytes(down.cpu_ptr.cast::<u8>(), 0xcc,4096);
        std::ptr::write_bytes(a.cpu_ptr.cast::<u8>(),0,4096);
        std::ptr::write_bytes(t.cpu_ptr.cast::<u8>(),0,4096);
    }
    if partial {
        for i in 0..2 {
            let p = base+i*64;
            copy(b,&up,p as u64,&a,(160+i*128) as u64,48);
            expected[p..p+48].copy_from_slice(&input[p..p+48]);
            let dest=320+i*128;
            rect[dest..dest+48].copy_from_slice(&input[p..p+48]);
        }
        upload(b,&a,160,128,&t,16,8,10,6);
        for i in 0..2 {
            copy(b,&a,160+i*128,&down,base as u64+i*64,48);
        }
    } else {
        let off = base as u64;
        if aligned {
            upload(b,&up,off,128,&a,0,0,32,16);
        } else {
            copy(b,&up,off,&a,0,512);
        }
        upload(b,&a,144,128,&t,8,4,16,8);
        if aligned {
            assert_eq!(nm_v2_batch_blit_copy_texture_to_buffer(b,
                a.token_id,a.token_generation,a.token_kind,a.token_flags,
                0,32,16,128,0,0,32,16,down.token_id,down.token_generation,down.token_kind,down.token_flags,off,128),NM_V2_OK);
        } else {
            copy(b,&a,0,&down,off,512);
        }
        expected[base..base+512].copy_from_slice(&input[base..base+512]);
        for i in 0..2 {
            let src=base+144+i*128;
            let dest=160+i*128;
            rect[dest..dest+64].copy_from_slice(&input[src..src+64]);
        }
    }
    assert_eq!(unsafe{*down.cpu_ptr.cast::<u8>().add(base)},0xcc,"encoded before submission");
    if reject { nm_v2_test_set_force_submit_status(dev,1,-536870212); }
    let mut fence = 0;
    let rc=nm_v2_batch_commit(dev,b,&mut fence);
    if reject {
        assert_ne!(rc,NM_V2_OK);
        expected.fill(0xcc);
        rect.fill(0);
    } else {
        assert_eq!(rc,NM_V2_OK);
        assert_eq!(nm_v2_wait_fence(dev,fence,1000000000),NM_V2_OK);
    }
    let observed=unsafe{std::slice::from_raw_parts(down.cpu_ptr.cast::<u8>(),4096)};
    let sub=unsafe{std::slice::from_raw_parts(t.cpu_ptr.cast::<u8>(),4096)};
    let wrong=observed.iter().zip(&expected).filter(|(x,y)|x!=y).count();
    let other=sub.iter().zip(&rect).filter(|(x,y)|x!=y).count();
    eprintln!("BC7 partial={partial} reject={reject} aligned={aligned} rc={rc} fence={fence} first={} expected={} bytes_different={wrong} rect_mismatch={other}",observed[base],expected[base]);
    nm_v2_batch_destroy(b);
    nm_v2_device_destroy(dev);
    assert_eq!(wrong,0,"BC7 readback or padding mismatch");
    assert_eq!(other,0,"BC7 rectangle mismatch");
}

#[test]
fn offset_one_full_bc7() {scenario(false,false,false)}
#[test]
fn offset_one_partial_bc7() {scenario(true,false,false)}
#[test]
fn aligned_bc7() {scenario(false,false,true)}
#[test]
fn rejected_submission_does_not_write() {scenario(false,true,false)}
