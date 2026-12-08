use godot::prelude::*;

pub mod ffi_bindings;
pub mod runner;

struct SpadeBridgeExtension;

#[gdextension]
unsafe impl ExtensionLibrary for SpadeBridgeExtension {}
