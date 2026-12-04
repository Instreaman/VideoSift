using System.Collections.ObjectModel;
using System.Diagnostics;
using System.Globalization;
using CommunityToolkit.Mvvm.ComponentModel;
using VideoSift.Desktop.Data;

namespace VideoSift.Desktop.ViewModels;

public enum Page { Overview, Tasks, Library, Performance, Settings }
public enum ReaderLayout { Workbench, Reading }

public sealed partial class Workspace : ObservableObject
{
    private readonly CoreClient core;
    private readonly List<StudyNote> notes = [];
    public ObservableCollection<StudyNote> Results { get; } = [];
    public ObservableCollection<CoreTask> Tasks { get; } = [];
    [ObservableProperty] private Page page;
    [ObservableProperty] private ReaderLayout layout;
    [ObservableProperty] private string query = "";
    [ObservableProperty] private StudyNote? current;
    [ObservableProperty] private Passage? passage;
    [ObservableProperty] private Citation? evidence;
    [ObservableProperty] private string taskId = "";
    [ObservableProperty] private CoreTask? selectedTask;
    [ObservableProperty] private string? videoName;
    [ObservableProperty] private string? diagnostic;
    public string? RpcCode { get; private set; }
    [ObservableProperty] private bool busy;
    [ObservableProperty] private TaskProgress? progress;
    [ObservableProperty] private double workingSetMiB;
    [ObservableProperty] private string sampledAt = "";
    public IReadOnlySet<string> Capabilities { get; private set; } = new HashSet<string>();
    public IReadOnlyList<StudyNote> Recent => notes;
    public Workspace() : this(new CoreClient()) { }
    internal Workspace(CoreClient core) => this.core = core;

    public void Add(StudyNote note)
    {
        notes.RemoveAll(n => n.VideoId == note.VideoId && n.TaskId == note.TaskId);
        notes.Insert(0, note);
        Query = "";
        Filter();
        Current = note;
        OnPropertyChanged(nameof(Recent));
        Page = Page.Library;
    }

    partial void OnQueryChanged(string value) => Filter();
    private void Filter()
    {
        var prior = Current;
        var term = Query.Trim();
        var matches = notes.Where(n => term.Length == 0 || n.Title.Contains(term, StringComparison.OrdinalIgnoreCase)
            || n.Passages.Any(p => p.Body.Contains(term, StringComparison.OrdinalIgnoreCase)
                || p.Fields.Any(f => f.Text.Contains(term, StringComparison.OrdinalIgnoreCase) ||
                    (f.Answer?.Contains(term, StringComparison.OrdinalIgnoreCase) ?? false))
                || p.Citations.Any(c => c.Quote.Contains(term, StringComparison.OrdinalIgnoreCase)))).ToList();
        // Bound selectors may clear Current when the collection changes.
        Results.Clear();
        foreach (var n in matches) Results.Add(n);
        Current = prior != null && matches.Contains(prior) ? prior : matches.FirstOrDefault();
    }

    partial void OnCurrentChanged(StudyNote? value) => Passage = value?.Passages.FirstOrDefault();
    partial void OnPassageChanged(Passage? value) => Evidence = null;
    partial void OnSelectedTaskChanged(CoreTask? value)
    {
        Progress = null;
        if (value != null) TaskId = value.Id;
    }

    public void Sample()
    {
        using var process = Process.GetCurrentProcess();
        WorkingSetMiB = Math.Round(process.WorkingSet64 / 1048576d, 1);
        SampledAt = DateTimeOffset.Now.ToString("HH:mm:ss", CultureInfo.InvariantCulture);
    }

    public bool CanRequest(string method)
    {
        if (Busy || string.IsNullOrWhiteSpace(TaskId)) return false;
        if (method == "task.get") return true;
        if (SelectedTask?.Id != TaskId || !Capabilities.Contains(method)) return false;
        return method switch
        {
            "task.pause" => SelectedTask.State is "queued" or "running",
            "task.cancel" => SelectedTask.State is "queued" or "running" or "pause_requested" or "paused" or "waiting_provider" or "interrupted",
            "task.resume" => SelectedTask.State is "paused" or "waiting_provider" or "interrupted",
            _ => false
        };
    }

    public async Task RequestAsync(string method, CancellationToken token)
    {
        if (!CanRequest(method)) return;
        string id = TaskId;
        Busy = true;
        Progress = null;
        RpcCode = null;
        Diagnostic = null;
        try
        {
            var reply = await core.RequestAsync(method, id, token);
            Capabilities = reply.Capabilities;
            var previous = Tasks.FirstOrDefault(t => t.Id == id);
            if (previous != null) Tasks[Tasks.IndexOf(previous)] = reply.Task;
            else Tasks.Insert(0, reply.Task);
            SelectedTask = reply.Task;
            Progress = reply.Progress;
        }
        catch (CoreRejection e)
        {
            Capabilities = e.Capabilities ?? new HashSet<string>();
            RpcCode = e.Category == null ? e.Code.ToString(CultureInfo.InvariantCulture) : $"{e.Code} ({e.Category})";
            Diagnostic = e.Recoverable ? "CoreRejectedRecoverable" : "CoreRejected";
        }
        catch (Exception e) when (e is IOException or System.Net.Sockets.SocketException or UnauthorizedAccessException
            or ArgumentException or TimeoutException or OperationCanceledException or NotSupportedException or System.Text.Json.JsonException
            or InvalidDataException)
        {
            Capabilities = new HashSet<string>();
            Diagnostic = e switch
            {
                OperationCanceledException or TimeoutException => "CoreTimeout",
                InvalidDataException or System.Text.Json.JsonException => "CoreInvalid",
                NotSupportedException => "CoreUnsupported",
                ArgumentException => "InvalidTaskId",
                _ => "CoreOffline"
            };
        }
        finally { Busy = false; }
    }
}
