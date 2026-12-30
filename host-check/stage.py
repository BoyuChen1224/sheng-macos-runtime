"""Add isolated regression tests and, in trial mode, a host-mock-only linear copy model."""
import hashlib
import shutil
import sys
from pathlib import Path

root = Path.cwd().resolve()
assets = Path(__file__).resolve().parent
mode = sys.argv[1]
if mode not in ("baseline", "trial"):
    raise SystemExit("use baseline or trial")
pins = {
    "rust/backend-xnu-adreno/src/transport.rs": "e481fa99a54dfe86f8fbffa3482d5b589224acd69cbe6efcc604d0f528013dac",
    "rust/native-metal-v2-ffi/src/lib.rs": "d4d2d7357841f5a0ead8add377a3a5fe1ee256070c272db33e235304691ea43e",
    "rust/backend-xnu-adreno/Cargo.toml": "8b99273e358e930393490e34dd0e694fa2320f3e809b56aae80528d7e9f945fe",
    "rust/native-metal-v2-ffi/Cargo.toml": "cdba7e9293b7929ac9825494abab077898a0695046bd87c963f0bbb1ce73f890",
    "objc/NativeAdrenoMetalV2/tests/nmv2_objc_runtime_test.mm": "9ab8cc420be0d56d0b955fe3cac0d9ceea4b55b39db8317226ffc73c959ab2b3",
    "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm": "d79b210c854b43606db4147be80ecae4d1d6e58f323b903f170ecc6c744eee61",
    "tools/run_objc_tests.py": "cbfeeb34d52a5d8ef38b876861466e00e6caa3a896f037c46a64f6cbb9c08e74",
}

for path, expected in pins.items():
    p = root / path
    if not p.resolve().is_relative_to(root) or hashlib.sha256(p.read_bytes()).hexdigest() != expected:
        raise SystemExit("not a fresh pinned test checkout: " + path)
if root.name not in ("baseline", "trial"):
    raise SystemExit("select a disposable test checkout")
ffi = root / "rust/native-metal-v2-ffi"
backend = root / "rust/backend-xnu-adreno"
lib = ffi / "src/lib.rs"
source = lib.read_text()
shutil.copyfile(assets / "blit_check.rs", ffi / "src/blit_check.rs")
source += '\n#[cfg(all(test, feature = "host-mock"))]\nmod blit_check;\n'
if mode == "trial":
    def change(s, old, new):
        if s.count(old) != 1:
            raise SystemExit("unknown source layout")
        return s.replace(old, new)
    manifest = ffi / "Cargo.toml"
    manifest.write_text(change(manifest.read_text(), "host-mock = []", 'host-mock = ["backend-xnu-adreno/host-mock"]'))
    manifest = backend / "Cargo.toml"
    manifest.write_text(manifest.read_text() + "\n[features]\nhost-mock = []\n")
    mod = backend / "src/transport.rs"
    mod.write_text(mod.read_text() + '\n#[cfg(feature = "host-mock")]\n#[path = "linear_blit.rs"]\npub mod linear_blit;\n')
    shutil.copyfile(assets / "linear_blit.rs", backend / "src/linear_blit.rs")
    anchor = "        // " + chr(96) + "recycled_vecs" + chr(96) + " & " + chr(96) + "scratch" + chr(96) + " are returned by "
    source = change(source, anchor, '''        #[cfg(feature = "host-mock")]
        let host_copies = backend_xnu_adreno::transport::linear_blit::collect(&recycled_vecs);
''' + anchor)
    marker = '''                .submit_ibs_with_manifest(&[&nop], &scoped_imports, None, 5_000_000_000)
            {
                Ok(f) => (f, false),'''
    source = change(source, marker, marker.replace("Ok(f) => (f, false),",'''Ok(f) => {
                    #[cfg(feature = "host-mock")]
                    g.backend.transport_mut().replay_linear_blits(&host_copies);
                    (f, false)
                }'''))
lib.write_text(source)
print("Prepared", mode, "with unmodified Objective-C++ tests and driver")
