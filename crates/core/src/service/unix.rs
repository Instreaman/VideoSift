use nix::unistd::Uid;
use std::fs::{self, File};
use std::io;
use std::os::unix::fs::{DirBuilderExt, FileTypeExt, MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use tokio::net::{UnixListener, UnixStream};

pub(super) struct Endpoint {
    listener: UnixListener,
    path: PathBuf,
    _lock: File,
}

fn verify_dir(path: &Path) -> io::Result<()> {
    let info = fs::symlink_metadata(path)?;
    if !path.is_absolute()
        || !info.is_dir()
        || info.uid() != Uid::effective().as_raw()
        || info.mode() & 0o777 != 0o700
    {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    Ok(())
}

impl Endpoint {
    pub fn bind() -> io::Result<Self> {
        let root =
            PathBuf::from(std::env::var_os("XDG_RUNTIME_DIR").ok_or(io::ErrorKind::NotFound)?);
        verify_dir(&root)?;
        let dir = root.join("videosift");
        match fs::DirBuilder::new().mode(0o700).create(&dir) {
            Err(e) if e.kind() != io::ErrorKind::AlreadyExists => return Err(e),
            _ => {}
        }
        verify_dir(&dir)?;
        let lock = File::options()
            .write(true)
            .create(true)
            .truncate(false)
            .open(dir.join("endpoint.lock"))?;
        lock.try_lock().map_err(io::Error::from)?;
        let path = dir.join("core.sock");
        match fs::symlink_metadata(&path) {
            Ok(m) if m.file_type().is_socket() && m.uid() == Uid::effective().as_raw() => {
                fs::remove_file(&path)?
            }
            Ok(_) => return Err(io::ErrorKind::AlreadyExists.into()),
            Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e),
            _ => {}
        }
        let listener = UnixListener::bind(&path)?;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600))?;
        Ok(Self {
            listener,
            path,
            _lock: lock,
        })
    }
    pub async fn accept(&mut self) -> io::Result<UnixStream> {
        loop {
            let (stream, _) = self.listener.accept().await?;
            if stream.peer_cred()?.uid() == Uid::effective().as_raw() {
                return Ok(stream);
            }
        }
    }
}
impl Drop for Endpoint {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
    }
}
