# sheng macOS component builds

This manual GitHub Actions workflow uses the standard public macOS 26 runner. It follows the Xcode selection and 16 KiB page setting of the [sheng community package job](https://github.com/lihaoyun6/Sheng-XNU-DualBooter/blob/a41bf057318caa764bdf21229bc4e3ac4f79574f/.github/workflows/package.yml).

The components job builds the audio HAL, power bridge, Bluetooth tools, sensor service and Wi-Fi client using pinned public repositories. It verifies the CPU subtype and ad hoc signature of each output with Apple tools. The component archives and their checksum report are retained for one day. The sensor service follows the upstream arm64 profile. The other targets use arm64e.

The separate Metal job runs [NativeMetal's macOS host tests](https://github.com/UniXNU/NativeMetal/blob/2ff51c48d99817a3ae586108388e8a3af4cd219b/.github/workflows/pr-checks.yml) with a mock transport. Only a disposable host checkout gets the linear-copy model in `host-check/`. The original Objective-C++ code, test assertions and launcher stay unchanged. The mock replays owned, mapped, linear copies only after successful submission. The host tests do not execute GPU instructions or produce a driver. They do not qualify device rendering.

This workflow does not install services, deploy to devices, repackage Apple binaries or publish firmware. The archives are intermediate build results. They are not boot images. An ad hoc signature does not establish Apple approval or device compatibility.

## Sources

* [UniXNU-sheng](https://github.com/UniXNU/UniXNU-sheng/tree/d08f67e108e3a123ad42b42c308fbc417da20951)
* [UniXNU](https://github.com/UniXNU/UniXNU/tree/114d5fa7cfd0a8108a5c40e95dea0fd6c6aa1197)
* [Ath12kWifi](https://github.com/UniXNU/Ath12kWifi/tree/247804bdb864f8ac7c7f3f105ed00954ebaae171)
* [QcaBluetooth](https://github.com/UniXNU/QcaBluetooth/tree/2e10ce0cb3282d24ba511dc3ac11b9d108ec2073)
* [NativeTouchID](https://github.com/UniXNU/NativeTouchID/tree/efd6177d0dc3057c9be8e8e601cdad8f61c10648)

All upstream source and binary components retain their respective licenses. No device secrets or local files are needed to dispatch this workflow.
