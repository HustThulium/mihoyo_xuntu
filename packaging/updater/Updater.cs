using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

internal static class Updater
{
    private const string Executable = "RouteOverlay.exe";
    private const string Samples = "发布包样例资源";
    private const string Journal = ".routeoverlay-update-state";
    private const int MoveRetryMilliseconds = 8000;
    private static readonly string[] ProgramFiles = {
        "_internal", "THIRD_PARTY_LICENSES", "README.md", "RELEASE_NOTES.md", "THIRD_PARTY_NOTICES.md"
    };
    private static readonly Encoding Utf8 = new UTF8Encoding(false);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBox(IntPtr owner, string text, string title, uint type);

    public static int Main(string[] args)
    {
        bool interactive = args.Length == 0 && !Console.IsInputRedirected && !Console.IsOutputRedirected;
        Console.OutputEncoding = Encoding.UTF8;
        string updater = AppDomain.CurrentDomain.BaseDirectory;
        string handshake = null;
        try
        {
            if (args.Length == 5 && args[0] == "--online")
            {
                if (!Regex.IsMatch(args[3], @"\A[0-9a-f]{32}\z"))
                    throw new ArgumentException("在线更新标识无效。");
                handshake = Child(updater, "handoff-" + args[3]);
                return OnlineUpdate(InstallDirectory(args[1]), updater, Int32.Parse(args[2]),
                                    handshake, ParseVersion(args[4]));
            }

            string install;
            if (args.Length == 0)
                install = Directory.GetParent(updater.TrimEnd(Path.DirectorySeparatorChar)).FullName;
            else if (args.Length == 2 && args[0] == "--install-dir")
                install = args[1];
            else
                throw new ArgumentException("用法：RouteOverlay-Updater.exe [--install-dir <循图目录>]");

            install = InstallDirectory(install);
            using (LockInstallation(install))
            {
                RequireClosed(Child(install, Executable));
                Recover(install);
                Upgrade(install, updater, ReadVersion(Child(install, Executable)), ReadManifest(updater));
            }
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine("升级失败：" + error.Message);
            if (handshake != null)
                TryIo(() => File.WriteAllText(handshake + ".error", error.Message, Utf8));
            return 1;
        }
        finally
        {
            if (interactive)
            {
                Console.WriteLine("按 Enter 关闭。");
                Console.ReadLine();
            }
        }
    }

    private static string InstallDirectory(string path)
    {
        string install = new DirectoryInfo(path).FullName;
        if (!Directory.Exists(install))
            throw new IOException("找不到原循图程序目录。");
        RejectReparsePoint(install);
        return install;
    }

    private static FileStream LockInstallation(string install)
    {
        string path = Child(install, ".routeoverlay-update.lock");
        if (Exists(path))
            RejectReparsePoint(path);
        return new FileStream(path, FileMode.OpenOrCreate, FileAccess.Write, FileShare.None,
                              1, FileOptions.DeleteOnClose);
    }

    private static int OnlineUpdate(string install, string updater, int pid, string handshake, Version expected)
    {
        Console.Title = "循图升级程序";
        string exe = Child(install, Executable);
        string error = null;
        bool restart = false;
        using (Process parent = Process.GetProcessById(pid))
        using (LockInstallation(install))
        {
            // Keep the process handle open so a reused PID cannot satisfy the handoff.
            if (parent.Handle == IntPtr.Zero ||
                !String.Equals(parent.MainModule.FileName, exe, StringComparison.OrdinalIgnoreCase))
                throw new IOException("当前运行实例与目标目录不一致。");
            if (File.Exists(Child(install, Journal)))
                throw new IOException("上一次更新中断，请对原目录重新运行离线升级器。");
            Version installed = ReadVersion(exe);
            Manifest manifest = ReadManifest(updater);
            if (manifest.Version != expected || installed >= expected)
                throw new IOException("在线更新的目标版本与当前版本不匹配。");
            if (HasRunningInstance(exe, pid))
                throw new InvalidOperationException("同一目录的另一个循图实例正在运行。关闭其他实例后，可以重试更新。");
            Report(install, "正在等待循图退出…");
            using (File.Create(handshake + ".ready")) { }
            Stopwatch wait = Stopwatch.StartNew();
            while (!parent.WaitForExit(200))
            {
                if (File.Exists(handshake + ".cancel"))
                    return 0;
                if (wait.ElapsedMilliseconds >= 60000)
                    throw new IOException("等待循图退出超时。");
            }
            if (!File.Exists(handshake + ".commit") || File.Exists(handshake + ".cancel"))
                return 0;

            try
            {
                Upgrade(install, updater, installed, manifest);
                restart = true;
            }
            catch (Exception failure)
            {
                error = failure.Message;
                Report(install, "安装失败：" + error);
                if (!File.Exists(Child(install, Journal)))
                    TryIo(() => { restart = ReadVersion(exe) == installed; });
            }
            WriteResult(install, expected, error);
            if (restart)
                TryIo(() => File.Delete(Child(updater, "payload.zip")));
        }

        if (!restart)
        {
            MessageBox(IntPtr.Zero, error + "\n\n详情：" + Child(install, "logs\\update.log"),
                       "循图更新失败", 0x10);
            return 1;
        }
        if (error != null && HasRunningInstance(exe))
            return 1;
        try
        {
            var start = new ProcessStartInfo(exe) {
                WorkingDirectory = install, UseShellExecute = false
            };
            start.EnvironmentVariables["PYINSTALLER_RESET_ENVIRONMENT"] = "1";
            using (Process.Start(start)) { }
        }
        catch (Exception failure)
        {
            Report(install, "无法自动启动循图：" + failure.Message);
            MessageBox(IntPtr.Zero, "请手动打开程序：\n" + exe + "\n\n" + failure.Message,
                       "无法启动循图", 0x30);
            return 1;
        }
        return error == null ? 0 : 1;
    }

    private static void Upgrade(string install, string updater, Version installed, Manifest manifest)
    {
        if (installed == manifest.Version)
        {
            Report(install, "循图已是 " + installed + "。");
            return;
        }
        if (installed > manifest.Version)
            throw new InvalidOperationException("当前版本已高于此更新包的版本。");
        string exe = Child(install, Executable);
        RequireClosed(exe);
        Transaction update = new Transaction(install, installed, manifest.Version,
                                             Guid.NewGuid().ToString("N").Substring(0, 12));
        Report(install, "正在校验并解包 " + manifest.Version + "…");
        try
        {
            using (FileStream stream = File.OpenRead(Child(updater, "payload.zip")))
            {
                using (SHA256 sha = SHA256.Create())
                {
                    string hash = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "");
                    if (!String.Equals(hash, manifest.Hash, StringComparison.OrdinalIgnoreCase))
                        throw new IOException("更新包 SHA-256 校验失败，请重新下载。");
                }
                stream.Position = 0;
                using (var archive = new ZipArchive(stream, ZipArchiveMode.Read, true))
                {
                    RequireSpace(install, archive);
                    Directory.CreateDirectory(update.Work);
                    archive.ExtractToDirectory(update.Work);
                }
            }
            if (ReadVersion(Child(update.Incoming, Executable)) != manifest.Version)
                throw new IOException("更新包内程序与清单版本不一致。");
            foreach (string name in ProgramFiles)
            {
                string source = Child(update.Incoming, name);
                if (!Exists(source))
                    throw new IOException("更新包缺少程序文件：" + name);
                RejectReparsePoint(source);
            }
            string samples = Child(update.Incoming, Samples);
            if (Directory.Exists(samples))
                CheckSampleDestinations(samples, Child(install, Samples));

            RequireClosed(exe);
            Directory.CreateDirectory(update.Backup);
            update.Record();
            Report(install, "正在备份并替换程序文件…");
            Move(exe, Child(update.Backup, Executable));
            foreach (string name in ProgramFiles)
            {
                string target = Child(install, name);
                if (Exists(target))
                    Move(target, Child(update.Backup, name));
                Move(Child(update.Incoming, name), target);
            }
            // Publishing the new entry point is the commit point for program files.
            Move(Child(update.Incoming, Executable), exe);
            Recover(install);
        }
        catch (Exception failure)
        {
            if (File.Exists(Child(install, Journal)))
            {
                try { Recover(install); }
                catch (Exception recovery)
                {
                    throw new IOException(failure.Message + "\n恢复未完成。旧版备份位于 " + update.Backup +
                                          "\n恢复错误：" + recovery.Message, failure);
                }
            }
            else
            {
                RemoveDirectory(update.Work);
                RemoveDirectory(update.Backup);
            }
            throw;
        }
    }

    private static void Recover(string install)
    {
        string journal = Child(install, Journal);
        if (!File.Exists(journal))
            return;
        RejectReparsePoint(journal);
        string[] record = File.ReadAllLines(journal);
        if (record.Length != 3 || !Regex.IsMatch(record[2], @"\A[0-9a-f]{12}\z"))
            throw new IOException("更新恢复记录无效：" + journal);
        Transaction update = new Transaction(install, ParseVersion(record[0]), ParseVersion(record[1]), record[2]);
        RejectReparsePoint(update.Work);
        RejectReparsePoint(update.Backup);
        RejectReparsePoint(update.Incoming);
        string exe = Child(install, Executable);
        bool committed = File.Exists(exe) && ReadVersion(exe) == update.Target;
        if (committed)
        {
            string samples = Child(update.Incoming, Samples);
            if (Directory.Exists(samples))
            {
                try { MergeSamples(samples, Child(install, Samples)); }
                catch (Exception error) { Report(install, "部分随附样例未能补齐：" + error.Message); }
            }
        }
        else
        {
            Report(install, "正在恢复旧版程序…");
            foreach (string name in ProgramFiles)
                Restore(update, name);
            Restore(update, Executable);
            if (ReadVersion(exe) != update.Installed)
                throw new IOException("旧版程序版本与恢复记录不一致。");
        }
        File.Delete(journal);
        RemoveDirectory(update.Work);
        if (committed)
            Report(install, "升级完成。旧版程序备份位于 " + update.Backup);
        else
            RemoveDirectory(update.Backup);
    }

    private static void Restore(Transaction update, string name)
    {
        string current = Child(update.Install, name);
        string staged = Child(update.Incoming, name);
        string backup = Child(update.Backup, name);
        // A missing staged file means the replacement was already moved into place.
        if (!Exists(staged) && Exists(current))
            Move(current, staged);
        if (Exists(backup))
            Move(backup, current);
    }

    private static void MergeSamples(string source, string destination)
    {
        RejectReparsePoint(source);
        Directory.CreateDirectory(destination);
        RejectReparsePoint(destination);
        foreach (string file in Directory.GetFiles(source))
        {
            string target = Child(destination, Path.GetFileName(file));
            if (!Exists(target))
                Move(file, target);
        }
        foreach (string folder in Directory.GetDirectories(source))
            MergeSamples(folder, Child(destination, Path.GetFileName(folder)));
    }

    private static void CheckSampleDestinations(string source, string destination)
    {
        if (File.Exists(destination))
            throw new IOException("样例目录与已有文件冲突：" + destination);
        if (!Directory.Exists(destination))
            return;
        RejectReparsePoint(destination);
        foreach (string file in Directory.GetFiles(source))
        {
            string target = Child(destination, Path.GetFileName(file));
            if (Directory.Exists(target))
                throw new IOException("样例文件与已有目录冲突：" + target);
        }
        foreach (string folder in Directory.GetDirectories(source))
            CheckSampleDestinations(folder, Child(destination, Path.GetFileName(folder)));
    }

    private static void RequireSpace(string install, ZipArchive archive)
    {
        long required = 16 * 1024 * 1024;
        foreach (ZipArchiveEntry entry in archive.Entries)
            required = checked(required + entry.Length);
        string root = Path.GetPathRoot(install);
        if (root.Length <= 3 && new DriveInfo(root).AvailableFreeSpace < required)
            throw new IOException("程序所在磁盘的可用空间不足，无法解包更新。");
    }

    private static Manifest ReadManifest(string folder)
    {
        string[] lines = File.ReadAllLines(Child(folder, "payload.txt"));
        if (lines.Length != 2 || !Regex.IsMatch(lines[1], @"\A[0-9a-fA-F]{64}\z"))
            throw new IOException("更新包清单无效。");
        return new Manifest { Version = ParseVersion(lines[0]), Hash = lines[1] };
    }

    private static Version ParseVersion(string text)
    {
        Version version;
        if (!Version.TryParse(text, out version) || version.Build < 0 || version.Revision >= 0)
            throw new IOException("更新包版本无效。");
        return version;
    }

    private static Version ReadVersion(string path)
    {
        if (!File.Exists(path))
            throw new IOException("找不到循图程序：" + path);
        RejectReparsePoint(path);
        FileVersionInfo info = FileVersionInfo.GetVersionInfo(path);
        if (info.OriginalFilename != Executable || info.ProductName != "循图")
            throw new IOException("无法识别循图程序版本：" + path);
        return ParseVersion(info.ProductVersion);
    }

    private static void RequireClosed(string exe)
    {
        if (HasRunningInstance(exe))
            throw new InvalidOperationException("请先退出这个目录中的循图，再运行更新程序。");
    }

    private static bool HasRunningInstance(string exe, int exceptPid = 0)
    {
        bool running = false;
        foreach (Process process in Process.GetProcessesByName("RouteOverlay"))
        {
            using (process)
            {
                if (process.Id == exceptPid)
                    continue;
                string path;
                try { path = process.MainModule.FileName; }
                catch (InvalidOperationException) { continue; }
                catch (System.ComponentModel.Win32Exception) { continue; }
                if (String.Equals(path, exe, StringComparison.OrdinalIgnoreCase))
                    running = true;
            }
        }
        return running;
    }

    private static void Report(string install, string message)
    {
        TryIo(() => Console.WriteLine(message));
        TryIo(() => {
            string path = LogPath(install, "update.log");
            File.AppendAllText(path, DateTime.Now.ToString("s") + " " + message + "\n", Utf8);
        });
    }

    private static void WriteResult(string install, Version version, string error)
    {
        TryIo(() => {
            string result = LogPath(install, "update-result.txt");
            string next = result + "." + Guid.NewGuid().ToString("N") + ".tmp";
            string status = error == null ? "success" : "failed";
            string detail = Convert.ToBase64String(Utf8.GetBytes(error ?? ""));
            File.WriteAllText(next, status + "\n" + version + "\n" + detail + "\n", Utf8);
            if (File.Exists(result))
                File.Replace(next, result, null);
            else
                File.Move(next, result);
        });
    }

    private static string LogPath(string install, string name)
    {
        string folder = Child(install, "logs");
        Directory.CreateDirectory(folder);
        RejectReparsePoint(folder);
        string path = Child(folder, name);
        if (Exists(path))
            RejectReparsePoint(path);
        return path;
    }

    private static void TryIo(Action action)
    {
        try { action(); }
        catch (IOException error) { Console.Error.WriteLine(error.Message); }
        catch (UnauthorizedAccessException error) { Console.Error.WriteLine(error.Message); }
    }

    private static string Child(string parent, string name)
    {
        string prefix = Path.GetFullPath(parent).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        string path = Path.GetFullPath(Path.Combine(prefix, name));
        if (!path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            throw new IOException("更新路径超出目标目录：" + path);
        return path;
    }

    private static bool Exists(string path)
    {
        return File.Exists(path) || Directory.Exists(path);
    }

    private static void RejectReparsePoint(string path)
    {
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("更新路径包含符号链接或目录联接：" + path);
    }

    private static void Move(string source, string destination)
    {
        RejectReparsePoint(source);
        bool directory = Directory.Exists(source);
        Stopwatch retry = null;
        for (;;)
        {
            try
            {
                if (directory)
                    Directory.Move(source, destination);
                else
                    File.Move(source, destination);
                return;
            }
            catch (Exception error)
            {
                int code = error.HResult & 0xffff;
                if (!(error is IOException || error is UnauthorizedAccessException) ||
                    (code != 5 && code != 32 && code != 33))
                    throw;
                if (retry == null)
                {
                    retry = Stopwatch.StartNew();
                    TryIo(() => Console.WriteLine("正在等待 Windows 释放：" + Path.GetFileName(source)));
                }
                if (retry.ElapsedMilliseconds >= MoveRetryMilliseconds)
                    throw;
                Thread.Sleep(250);
            }
        }
    }

    private static void RemoveDirectory(string path)
    {
        if (Directory.Exists(path))
            TryIo(() => { RejectReparsePoint(path); Directory.Delete(path, true); });
    }

    private sealed class Manifest
    {
        public Version Version;
        public string Hash;
    }

    private sealed class Transaction
    {
        public readonly string Install, Work, Incoming, Backup;
        public readonly Version Installed, Target;
        private readonly string id;

        public Transaction(string install, Version installed, Version target, string id)
        {
            Install = install;
            Installed = installed;
            Target = target;
            this.id = id;
            Work = Child(install, ".routeoverlay-update-" + id);
            Incoming = Child(Work, "RouteOverlay");
            Backup = Child(install, "RouteOverlay-Backup-v" + installed + "-" + id);
        }

        public void Record()
        {
            string path = Child(Work, "transaction");
            using (var stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write))
            {
                byte[] data = Utf8.GetBytes(Installed + "\n" + Target + "\n" + id + "\n");
                stream.Write(data, 0, data.Length);
                stream.Flush(true);
            }
            File.Move(path, Child(Install, Journal));
        }
    }
}
