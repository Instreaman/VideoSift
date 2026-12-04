using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
using Avalonia.Markup.Xaml.Styling;

namespace VideoSift.Desktop;

public partial class App : Application
{
    private ResourceInclude? language;
    public string Culture { get; private set; } = "zh-CN";
    public override void Initialize()
    {
        AvaloniaXamlLoader.Load(this);
        SetLanguage(Culture);
    }

    public void SetLanguage(string culture)
    {
        Culture = culture == "en-US" ? "en-US" : "zh-CN";
        var uri = new Uri("avares://VideoSift.Desktop/");
        var next = new ResourceInclude(uri) { Source = new Uri(uri, $"Resources/{Culture}.axaml") };
        if (language != null) Resources.MergedDictionaries.Remove(language);
        Resources.MergedDictionaries.Add(next);
        language = next;
    }

    internal static string Word(string key) =>
        Current!.TryGetResource("S." + key, null, out var value) && value is string text ? text : throw new InvalidOperationException("Unknown UI resource: " + key);

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
            desktop.MainWindow = new MainWindow();
        base.OnFrameworkInitializationCompleted();
    }
}
