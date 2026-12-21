set windows-shell := ["pwsh", "-NoLogo", "-NoProfile", "-Command"]

default:
    @vx just --list

check:
    cargo fmt --all -- --check
    cargo test --locked
    cargo clippy --locked --all-targets -- -D warnings

windows-release-binary:
    cargo build --release --locked --target x86_64-pc-windows-msvc
