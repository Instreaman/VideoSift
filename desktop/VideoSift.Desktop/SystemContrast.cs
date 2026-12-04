using System.Runtime.InteropServices;
using Avalonia;
using Avalonia.Media;
using Avalonia.Platform;

namespace VideoSift.Desktop;

internal static class SystemContrast
{
    private static readonly Dictionary<string, int> SystemColors = new()
    {
        ["Bg"] = 5,
        ["Surface"] = 5,
        ["Text"] = 8,
        ["Secondary"] = 8,
        ["Border"] = 8,
        ["Accent"] = 13,
        ["OnAccent"] = 14,
        ["Error"] = 8,
        ["Success"] = 8,
        ["Warning"] = 8
    };

    [DllImport("user32.dll")]
    private static extern uint GetSysColor(int index);

    public static void Apply(PlatformColorValues values)
    {
        var resources = Application.Current!.Resources;
        foreach (var (key, index) in SystemColors)
        {
            if (values.ContrastPreference != ColorContrastPreference.High)
            {
                resources.Remove("Brush." + key);
                continue;
            }
            bool dark = values.ThemeVariant == PlatformThemeVariant.Dark;
            var color = index is 5 or 14 ? (dark ? Colors.Black : Colors.White) : (dark ? Colors.White : Colors.Black);
            if (OperatingSystem.IsWindows())
            {
                uint bgr = GetSysColor(index);
                color = Color.FromRgb((byte)bgr, (byte)(bgr >> 8), (byte)(bgr >> 16));
            }
            resources["Brush." + key] = new SolidColorBrush(color);
        }
    }
}
