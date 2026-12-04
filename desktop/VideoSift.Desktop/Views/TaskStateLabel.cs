using Avalonia;
using Avalonia.Controls;

namespace VideoSift.Desktop.Views;

public sealed class TaskStateLabel : TextBlock
{
    public static readonly StyledProperty<string?> StateProperty = AvaloniaProperty.Register<TaskStateLabel, string?>(nameof(State));
    public string? State { get => GetValue(StateProperty); set => SetValue(StateProperty, value); }

    protected override void OnPropertyChanged(AvaloniaPropertyChangedEventArgs change)
    {
        base.OnPropertyChanged(change);
        if (change.Property == StateProperty) Refresh();
    }

    internal void Refresh() => Text = State == null ? "" : App.Word(State);
}
