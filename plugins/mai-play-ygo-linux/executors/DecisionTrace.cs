using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using WindBot.Game;

namespace WindBot.Game.AI
{
    /// <summary>Private, bounded receipts. Queuing a response is not server acceptance.</summary>
    public static class DecisionTrace
    {
        private const long Limit = 64L * 1024 * 1024;
        private static readonly object Sync = new object();
        private static readonly List<int> Pending = new List<int>();
        private static readonly List<string> Reasons = new List<string>();
        private static string _path;
        private static bool _failed;
        private static int _sequence;
        private static int _currentQuestion;

        public static void Configure(string prefix)
        {
            lock (Sync)
            {
                _path = string.IsNullOrEmpty(prefix) ? null : prefix + ".trace.jsonl";
                _failed = false; _sequence = 0; _currentQuestion = 0;
                Pending.Clear(); Reasons.Clear();
            }
        }

        private static void Record(string kind, Dictionary<string, object> values)
        {
            if (_path == null || _failed) return;
            lock (Sync)
            {
                try
                {
                    values["schema"] = 1; values["event"] = kind;
                    values["sequence"] = ++_sequence;
                    values["created_at_ms"] = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
                    string body = JsonSerializer.Serialize(values) + "\n";
                    long size = File.Exists(_path) ? new FileInfo(_path).Length : 0;
                    if (size + System.Text.Encoding.UTF8.GetByteCount(body) > Limit)
                        throw new IOException("audit_size_limit");
                    File.AppendAllText(_path, body, new System.Text.UTF8Encoding(false));
                }
                catch (Exception)
                {
                    _failed = true;
                    Logger.WriteLine("Decision audit unavailable/64MiB limit reached; duel continues with incomplete receipts.");
                }
            }
        }

        public static void Question(int id, IList<string> lines)
        {
            lock (Sync)
            {
                if (_path == null || _failed) return;
                _currentQuestion = id;
                if (Pending.Count >= 1024) Pending.RemoveAt(0);
                if (!Pending.Contains(id)) Pending.Add(id);
                Record("question_emitted", new Dictionary<string, object> {
                    ["question_id"] = id, ["question_lines"] = lines.ToArray()
                });
            }
        }

        public static void Answer(int id, string answer)
        {
            Record("answer_read", new Dictionary<string, object> {
                ["question_id"] = id, ["answer"] = answer
            });
        }

        public static void Fallback(string kind, string reason, Duel duel = null)
        {
            lock (Sync)
            {
                if (Reasons.Count < 64) Reasons.Add(kind + ":" + reason);
                Record("fallback", new Dictionary<string, object> {
                    ["related_question_id"] = _currentQuestion > 0 ? (object)_currentQuestion : null,
                    ["kind"] = kind, ["reason"] = reason,
                    ["turn"] = duel?.Turn, ["phase"] = duel == null ? null : (object)(int)duel.Phase
                });
            }
        }

        private static object Identity(ClientCard card, int index, int? wireIndex = null)
        {
            return new { index, wire_index = wireIndex, code = card?.Id,
                controller = card?.Controller, location = card == null ? (int?)null : (int)card.Location,
                sequence = card?.Sequence };
        }

        public static void Selection(string kind, IList<ClientCard> cards, IList<ClientCard> selected,
            IList<int> wireIndexes = null, bool repaired = false)
        {
            Record(kind, new Dictionary<string, object> {
                ["question_id"] = _currentQuestion > 0 ? (object)_currentQuestion : null,
                ["selected"] = selected?.Select(card => Identity(card, cards.IndexOf(card) + 1,
                    wireIndexes == null || !cards.Contains(card) ? null : (int?)wireIndexes[cards.IndexOf(card)])).ToArray(),
                ["repaired_by_script"] = repaired
            });
        }

        public static void Wire(byte[] packet, bool queued)
        {
            lock (Sync)
            {
                Record(queued ? "wire_response_queued" : "wire_response_failed", new Dictionary<string, object> {
                    ["question_ids"] = Pending.ToArray(),
                    ["fallback_reasons"] = Reasons.ToArray(),
                    ["payload_hex"] = Convert.ToHexString(packet.Skip(1).ToArray()).ToLowerInvariant(),
                    ["server_acceptance_confirmed"] = false
                });
                Pending.Clear(); Reasons.Clear(); _currentQuestion = 0;
            }
        }
    }
}
