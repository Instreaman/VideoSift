using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using Avalonia.Controls;
using Avalonia.Platform;
using Avalonia.Threading;

namespace VideoSift.Desktop.Views;

// Media Foundation renders into its own native child. Avalonia owns the window.
[SupportedOSPlatform("windows")]
internal sealed class OriginalPlayer : NativeControlHost
{
    private readonly string path;
    private readonly long start;
    private readonly Action failed;
    private INativePlayer? player;
    private bool ready;

    internal OriginalPlayer(string path, long milliseconds, Action failed)
    {
        this.path = path;
        start = milliseconds;
        this.failed = failed;
        SizeChanged += (_, _) => { if (ready) TryPlayer(p => p.UpdateVideo()); };
    }

    protected override IPlatformHandle CreateNativeControlCore(IPlatformHandle parent)
    {
        var handle = base.CreateNativeControlCore(parent);
        try
        {
            var callback = new PlaybackEvents(Receive);
            Marshal.ThrowExceptionForHR(MFPCreateMediaPlayer(path, false, 0, callback, handle.Handle, out player));
        }
        catch (Exception e) when (e is COMException or DllNotFoundException or PlatformNotSupportedException)
        { Dispatcher.UIThread.Post(failed); }
        return handle;
    }

    private void Receive(int kind, int status)
    {
        if (player == null) return;
        if (status < 0 || kind == 10) { failed(); return; }
        if (kind == 6) // MEDIAITEM_SET
        {
            TryPlayer(p =>
            {
                var units = Guid.Empty; // MFP_POSITIONTYPE_100NS
                p.GetDuration(ref units, out var duration);
                if (start < 0 || start >= duration.Value / TimeSpan.TicksPerMillisecond)
                { failed(); return; }
                var position = new Position { Type = 20, Value = checked(start * TimeSpan.TicksPerMillisecond) };
                p.SetPosition(ref units, ref position);
            });
        }
        else if (kind == 3) // POSITION_SET
        {
            ready = true;
            TryPlayer(p => p.Play());
        }
    }

    internal void SetPlaying(bool play)
    {
        if (ready) TryPlayer(p => { if (play) p.Play(); else p.Pause(); });
    }

    internal long? CurrentMilliseconds()
    {
        if (!ready || player == null) return null;
        var units = Guid.Empty;
        try
        {
            player.GetPosition(ref units, out var position);
            return position.Value / TimeSpan.TicksPerMillisecond;
        }
        catch (COMException) { return null; }
    }

    private void TryPlayer(Action<INativePlayer> action)
    {
        try { if (player != null) action(player); }
        catch (COMException) { failed(); }
    }

    protected override void DestroyNativeControlCore(IPlatformHandle control)
    {
        ready = false;
        if (player is { } active)
        {
            player = null;
            try { active.Shutdown(); }
            finally { Marshal.FinalReleaseComObject(active); }
        }
        base.DestroyNativeControlCore(control);
    }

    [DllImport("mfplay.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int MFPCreateMediaPlayer(string url, bool autoplay, uint options,
        IPlaybackEvents callback, nint window, out INativePlayer player);

    [StructLayout(LayoutKind.Explicit, Size = 24)]
    private struct Position
    {
        [FieldOffset(0)] public ushort Type;
        [FieldOffset(8)] public long Value;
    }

    // Slots follow IMFPMediaPlayer in mfplay.h. Unused slots are never called.
    [ComImport, Guid("A714590A-58AF-430a-85BF-44F5EC838D85"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface INativePlayer
    {
        void Play();
        void Pause();
        void Stop();
        void FrameStep();
        void SetPosition(ref Guid units, ref Position position);
        void GetPosition(ref Guid units, out Position position);
        void GetDuration(ref Guid units, out Position duration);
        void SetRate(); void GetRate(); void GetSupportedRates(); void GetState();
        void CreateMediaItemFromURL(); void CreateMediaItemFromObject(); void SetMediaItem();
        void ClearMediaItem(); void GetMediaItem(); void GetVolume(); void SetVolume();
        void GetBalance(); void SetBalance(); void GetMute(); void SetMute();
        void GetNativeVideoSize(); void GetIdealVideoSize(); void SetVideoSourceRect();
        void GetVideoSourceRect(); void SetAspectRatioMode(); void GetAspectRatioMode();
        void GetVideoWindow(); void UpdateVideo(); void SetBorderColor(); void GetBorderColor();
        void InsertEffect(); void RemoveEffect(); void RemoveAllEffects(); void Shutdown();
    }
}

[ComVisible(true), Guid("766C8FFB-5FDB-4fea-A28D-B912996F51BD"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IPlaybackEvents
{
    [PreserveSig] void OnMediaPlayerEvent(nint header);
}

[ComVisible(true), ClassInterface(ClassInterfaceType.None)]
public sealed class PlaybackEvents(Action<int, int> receive) : IPlaybackEvents
{
    public void OnMediaPlayerEvent(nint header)
    {
        int kind = Marshal.ReadInt32(header), status = Marshal.ReadInt32(header, 4);
        Dispatcher.UIThread.Post(() => receive(kind, status));
    }
}
