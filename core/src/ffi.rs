//! The C and WebAssembly APIs borrow memory owned by a session. No caller
//! allocator crosses the boundary, including when the WASM heap grows.
use crate::api::{ABI, MAX_COMMAND, MAX_PAYLOAD, Session};
use std::ptr;

pub struct Handle {
    inner: Session,
    input: Vec<u8>,
    output: Vec<u8>,
}

#[unsafe(no_mangle)]
pub extern "C" fn acp_abi() -> u32 {
    ABI
}

#[unsafe(no_mangle)]
pub extern "C" fn acp_new() -> *mut Handle {
    Box::into_raw(Box::new(Handle {
        inner: Session::default(),
        input: vec![],
        output: vec![],
    }))
}

/// # Safety
/// The handle must be live and exclusively owned by the caller. Write at most
/// len bytes. The pointer expires on any subsequent call on this handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn acp_reserve(handle: *mut Handle, len: usize) -> *mut u8 {
    let Some(h) = (unsafe { handle.as_mut() }) else {
        return ptr::null_mut();
    };
    if len == 0 || len > MAX_COMMAND + MAX_PAYLOAD {
        return ptr::null_mut();
    }
    if h.input.capacity() > 4 << 20 && len < h.input.capacity() / 4 {
        h.input = Vec::new();
    }
    h.input.resize(len, 0);
    h.input.as_mut_ptr()
}

/// # Safety
/// The handle is live and exclusive, and the entire reservation is initialized.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn acp_run(handle: *mut Handle, command_len: usize) -> usize {
    let Some(h) = (unsafe { handle.as_mut() }) else {
        return 0;
    };
    let Some((cmd, body)) = h.input.split_at_checked(command_len) else {
        return 0;
    };
    h.output = h.inner.run(cmd, body);
    h.output.len()
}

/// # Safety
/// Only read the length returned by acp_run. The view becomes invalid on
/// the next call mutating this handle. Do not free or resize this buffer.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn acp_output(handle: *const Handle) -> *const u8 {
    let Some(h) = (unsafe { handle.as_ref() }) else {
        return ptr::null();
    };
    h.output.as_ptr()
}

/// # Safety
/// A non-null handle must be the sole remaining reference returned by acp_new.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn acp_free(handle: *mut Handle) {
    if !handle.is_null() {
        drop(unsafe { Box::from_raw(handle) });
    }
}
