#!/bin/bash
# 在 macOS 上一键构建长安启源 A07 适配的未签名 IPA。
# 用法：把整个工程目录拷到 Mac，终端执行：chmod +x 构建IPA.command && ./构建IPA.command
# 前置条件：Xcode（xcode-select 指向它）、Homebrew 或已安装 Rust（含 rustup）。
set -euo pipefail

cd "$(dirname "$0")"
echo ">>> 工程目录：$(pwd)"

# 0. 选择 Xcode
if [ -d "/Applications/Xcode.app" ]; then
  sudo xcode-select -s /Applications/Xcode.app/Contents/Developer
fi
xcodebuild -version

# 1. Rust iOS 目标
if command -v rustup >/dev/null 2>&1; then
  rustup target add aarch64-apple-ios
else
  echo "未找到 rustup，请先安装 Rust：https://rustup.rs" >&2
  exit 1
fi

# 2. 原生 CarLink 库 + 资源 + A07 补丁（脚本内含全部步骤）
bash Tools/build_carlink_direct.sh

# 3. 校验补丁幂等
python3 Tools/patch_carlink_shutdown.py .local/carlink-direct/upstream
python3 Tools/patch_carlink_control.py .local/carlink-direct/upstream
python3 Tools/patch_carlink_display.py .local/carlink-direct/upstream

# 4. 原生测试（可选失败不影响打包，这里保留以便发现问题）
cargo test --locked --manifest-path Native/CarLinkDirect/Cargo.toml || echo "警告：原生测试未全部通过"

# 5. 生成 Xcode 工程
python3 Tools/generate_project.py

# 6. 编译未签名 App
xcodebuild -project TDSCarKit.xcodeproj -scheme TDSCarKit \
  -configuration Release -sdk iphoneos -destination 'generic/platform=iOS' \
  -derivedDataPath build/ios CODE_SIGNING_ALLOWED=NO

# 7. 打包 IPA
mkdir -p build/package/Payload
cp -R build/ios/Build/Products/Release-iphoneos/TDSCarKit.app build/package/Payload/
cd build/package
zip -qr ../CarWithin-A07-unsigned.ipa Payload
cd ../../

echo ""
echo ">>> 完成：未签名 IPA 位于 $(pwd)/build/CarWithin-A07-unsigned.ipa"
echo ">>> 真机安装需用你自己的 Apple 签名材料重签；CarPlay 完整播放还需有效 MFi 身份。"
