use std::{io, mem::size_of, ptr};
use tokio::net::windows::named_pipe::{NamedPipeServer, ServerOptions};
use windows::Win32::Foundation::{CloseHandle, HANDLE, HLOCAL, LocalFree};
use windows::Win32::Security::{Authorization::*, *};
use windows::Win32::System::Threading::{GetCurrentProcess, OpenProcessToken};
use windows::core::{PCWSTR, PWSTR};

struct Descriptor(PSECURITY_DESCRIPTOR);
impl Drop for Descriptor {
    fn drop(&mut self) {
        // SAFETY: ConvertStringSecurityDescriptor allocated this descriptor with LocalAlloc.
        unsafe {
            LocalFree(Some(HLOCAL(self.0.0)));
        }
    }
}
impl Descriptor {
    fn current_user() -> windows::core::Result<Self> {
        // SAFETY: all output buffers remain live through conversion. The token and SID string
        // are released before returning; the returned descriptor owns a separate allocation.
        unsafe {
            let mut token = HANDLE::default();
            OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token)?;
            let mut n = 0;
            let _ = GetTokenInformation(token, TokenUser, None, 0, &mut n);
            let mut buf = vec![0usize; (n as usize).div_ceil(size_of::<usize>())];
            let read =
                GetTokenInformation(token, TokenUser, Some(buf.as_mut_ptr().cast()), n, &mut n);
            CloseHandle(token)?;
            read?;
            let user = &*buf.as_ptr().cast::<TOKEN_USER>();
            let mut sid = PWSTR::null();
            ConvertSidToStringSidW(user.User.Sid, &mut sid)?;
            let text = sid.to_string();
            LocalFree(Some(HLOCAL(sid.0.cast())));
            let text = text.map_err(|_| {
                windows::core::Error::from_hresult(windows::Win32::Foundation::E_INVALIDARG)
            })?;
            let sddl: Vec<u16> = format!("O:{text}D:P(A;;GA;;;{text})")
                .encode_utf16()
                .chain(Some(0))
                .collect();
            let mut descriptor = PSECURITY_DESCRIPTOR::default();
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                PCWSTR(sddl.as_ptr()),
                SDDL_REVISION_1,
                &mut descriptor,
                None,
            )?;
            Ok(Self(descriptor))
        }
    }
    fn pipe(&self, first: bool) -> io::Result<NamedPipeServer> {
        let mut sa = SECURITY_ATTRIBUTES {
            nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
            lpSecurityDescriptor: self.0.0,
            bInheritHandle: false.into(),
        };
        // SAFETY: the initialized attributes and self-owned descriptor outlive CreateNamedPipeW.
        unsafe {
            ServerOptions::new()
                .first_pipe_instance(first)
                .reject_remote_clients(true)
                .create_with_security_attributes_raw(
                    r"\\.\pipe\VideoSift.Core",
                    ptr::from_mut(&mut sa).cast(),
                )
        }
    }
}
pub(super) struct Endpoint {
    listener: NamedPipeServer,
    descriptor: Descriptor,
}
impl Endpoint {
    pub fn bind() -> io::Result<Self> {
        let descriptor = Descriptor::current_user().map_err(io::Error::other)?;
        let listener = descriptor.pipe(true)?;
        Ok(Self {
            descriptor,
            listener,
        })
    }
    pub async fn accept(&mut self) -> io::Result<NamedPipeServer> {
        self.listener.connect().await?;
        Ok(std::mem::replace(
            &mut self.listener,
            self.descriptor.pipe(false)?,
        ))
    }
}
