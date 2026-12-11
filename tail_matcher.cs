using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;

internal static class TailMatcher
{
    private const ulong Scale = 16777619UL;
    private const ulong Inverse = 9778875398352553115UL;
    private const string Alphabet = "abcdefghijklmnopqrstuvwxyz0123456789_#- !@%&()+,;=[]{}.'~^";

    private sealed class Target
    {
        public ulong Key;
        public bool IsTexture;
    }

    private sealed class Match
    {
        public string Directory;
        public bool IsTexture;
    }

    private sealed class Group
    {
        public string Prefix;
        public ulong Hash;
        public List<Target> Targets;
    }

    private static void Main(string[] args)
    {
        string root = args[0];
        var groups = new Dictionary<uint, List<Target>>();
        foreach (string line in File.ReadLines(Path.Combine(root, "keys.tsv")))
        {
            string[] fields = line.Split('\t');
            uint bucket = uint.Parse(fields[0], NumberStyles.HexNumber);
            List<Target> targets;
            if (!groups.TryGetValue(bucket, out targets))
                groups[bucket] = targets = new List<Target>();
            targets.Add(new Target {
                Key = ulong.Parse(fields[1], NumberStyles.HexNumber),
                IsTexture = fields[2] == "dds"
            });
        }

        string[] tails = File.ReadAllLines(Path.Combine(root, "tails.txt"));
        string[] dirs = File.ReadAllLines(Path.Combine(root, "directories.txt"));
        var jobs = new List<Group>();
        foreach (char a in Alphabet)
        foreach (char b in Alphabet)
        foreach (char c in Alphabet)
        foreach (char d in Alphabet)
        {
            ulong hash = (((((ulong)a * Scale) ^ b) * Scale ^ c) * Scale ^ d);
            List<Target> targets;
            if (groups.TryGetValue((uint)hash, out targets))
                jobs.Add(new Group {
                    Prefix = new string(new[] {a, b, c, d}), Hash = hash, Targets = targets
                });
        }

        var results = new List<string>[jobs.Count];
        Parallel.For(0, jobs.Count, new ParallelOptions { MaxDegreeOfParallelism = 5 }, i =>
        {
            Group job = jobs[i];
            var filenames = new Dictionary<ulong, List<Match>>();
            foreach (Target target in job.Targets)
            foreach (string dir in dirs)
            {
                ulong hash = target.Key;
                for (int j = dir.Length - 1; j >= 0; j--)
                    hash = unchecked((hash ^ dir[j]) * Inverse);
                List<Match> matches;
                if (!filenames.TryGetValue(hash, out matches))
                    filenames[hash] = matches = new List<Match>();
                matches.Add(new Match { Directory = dir, IsTexture = target.IsTexture });
            }
            var paths = new List<string>();
            foreach (string tail in tails)
            {
                ulong hash = job.Hash;
                foreach (char ch in tail)
                    hash = unchecked(hash * Scale) ^ ch;
                List<Match> matches;
                if (!filenames.TryGetValue(hash, out matches))
                    continue;
                string name = job.Prefix + tail;
                bool texture = name.EndsWith(".dds", StringComparison.Ordinal)
                    || name.EndsWith(".png", StringComparison.Ordinal)
                    || name.EndsWith(".tga", StringComparison.Ordinal);
                foreach (Match match in matches)
                    if (!match.IsTexture || texture)
                        paths.Add(match.Directory.Length == 0 ? name : match.Directory + "/" + name);
            }
            results[i] = paths;
        });
        File.WriteAllLines(Path.Combine(root, "matches.txt"),
            results.SelectMany(paths => paths).Distinct().OrderBy(path => path, StringComparer.Ordinal),
            new UTF8Encoding(false));
    }
}
