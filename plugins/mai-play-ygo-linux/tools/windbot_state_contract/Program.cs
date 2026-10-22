using System;
using System.Collections.Generic;
using System.Data;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using WindBot;
using WindBot.Game;
using WindBot.Game.AI;
using YGOSharp.OCGWrapper;
using YGOSharp.OCGWrapper.Enums;
using YGOSharp.Network;
using YGOSharp.Network.Enums;

internal sealed class StateProbeExecutor : Executor
{
    internal StateProbeExecutor(Duel duel) : base(null, duel) { }
}

internal static class Program
{
    private static void Require(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }

    private static ClientCard Make(int code, int side, CardLocation location, int sequence, int position = 1)
    {
        return new ClientCard(code, location, sequence, position) { Controller = side };
    }

    private static Duel NewDuel()
    {
        Duel duel = new Duel();
        duel.Fields[0].Init(38, 15, 0);
        duel.Fields[1].Init(35, 14, 1);
        duel.Fields[0].LifePoints = duel.Fields[1].LifePoints = 8000;
        duel.Turn = 3;
        duel.Player = 0;
        duel.Phase = DuelPhase.Main1;
        return duel;
    }

    private static void UpdateMonster(ClientCard monster, Duel duel)
    {
        using (MemoryStream stream = new MemoryStream())
        {
            using (BinaryWriter writer = new BinaryWriter(stream, Encoding.UTF8, true))
            {
                writer.Write((int)(Query.Level | Query.Attack | Query.Defence | Query.OverlayCard | Query.Counters | Query.Status));
                writer.Write(4);
                writer.Write(2300);
                writer.Write(1200);
                writer.Write(1);
                writer.Write(900);
                writer.Write(1);
                writer.Write((3 << 16) | 17);
                writer.Write(1);
            }
            stream.Position = 0;
            monster.Update(new BinaryReader(stream), duel);
        }
    }

    private static void LoadSyntheticCards(string path)
    {
        // 仅探针注入合成卡缓存，复用实际 DLL 的 NamedCard 构造器；不依赖生产卡库或原生 SQLite 包。
        DataTable table = new DataTable();
        string[] columns = { "id", "ot", "alias", "setcode", "type", "level", "race", "attribute", "atk", "def", "name", "desc" };
        for (int i = 0; i < columns.Length; ++i)
            table.Columns.Add(columns[i], i >= 10 ? typeof(string) : i == 3 ? typeof(long) : typeof(int));
        using (JsonDocument data = JsonDocument.Parse(File.ReadAllText(path)))
        {
            foreach (JsonElement card in data.RootElement.EnumerateArray())
                table.Rows.Add(card.GetProperty("id").GetInt32(), 1, 0, 0L, 33, 4, 1, 1, 1000, 1000, card.GetProperty("name").GetString(), card.GetProperty("desc").GetString());
        }
        typeof(NamedCardsManager).GetField("_cards", BindingFlags.NonPublic | BindingFlags.Static).SetValue(null, new Dictionary<int, NamedCard>());
        MethodInfo load = typeof(NamedCardsManager).GetMethod("LoadCard", BindingFlags.NonPublic | BindingFlags.Static);
        using (DataTableReader reader = table.CreateDataReader())
        {
            while (reader.Read())
                load.Invoke(null, new object[] { reader });
        }
    }

    private static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        Config.Load(new string[] { "BrainFile=" + args[0], "BrainFullControl=true", "BrainIdleChoice=true", "BrainNegateGate=true", "BrainTimeoutMs=5000", "BrainBudgetMs=30000", "BrainOppBudgetMs=30000", "BrainVerbose=false" });
        LoadSyntheticCards(args[1]);
        Duel duel = NewDuel();
        ClientCard first = Make(101, 0, CardLocation.Hand, 0, 8);
        ClientCard second = Make(107, 0, CardLocation.Hand, 1, 8);
        duel.Fields[0].Hand.Add(first);
        duel.Fields[0].Hand.Add(second);
        ClientCard monster = Make(102, 0, CardLocation.MonsterZone, 0);
        UpdateMonster(monster, duel);
        duel.Fields[0].MonsterZone[0] = monster;
        duel.Fields[0].SpellZone[0] = Make(103, 0, CardLocation.SpellZone, 0, 8);
        duel.Fields[0].Graveyard.Add(Make(104, 0, CardLocation.Grave, 0));
        duel.Fields[0].Banished.Add(Make(105, 0, CardLocation.Removed, 0, 8));
        duel.Fields[0].ExtraDeck[0].SetId(106);
        duel.Fields[0].ExtraDeck[0].Position = 4;
        ClientCard opponent = Make(202, 1, CardLocation.MonsterZone, 0);
        duel.Fields[1].MonsterZone[0] = opponent;
        duel.Fields[1].MonsterZone[1] = Make(207, 1, CardLocation.MonsterZone, 1);
        duel.Fields[1].SpellZone[0] = Make(203, 1, CardLocation.SpellZone, 0, 8);
        duel.Fields[1].Graveyard.Add(Make(204, 1, CardLocation.Grave, 0));
        duel.Fields[1].Banished.Add(Make(205, 1, CardLocation.Removed, 0, 8));
        duel.Fields[1].ExtraDeck[0].SetId(206);
        duel.Fields[1].ExtraDeck[0].Position = 4;
        for (int i = 0; i < 4; ++i)
            duel.Fields[1].Hand.Add(Make(888, 1, CardLocation.Hand, i, 8));
        duel.Fields[1].Deck[0].SetId(889);
        duel.Fields[0].Deck[0].SetId(890);
        ClientCard activated = Make(300, 1, CardLocation.Hand, 0, 8);
        duel.CurrentChain.Add(activated);
        duel.CurrentChainInfo.Add(new ChainInfo(activated, 1, -1));
        duel.LastChainPlayer = 1;
        BrainState.Note(duel, "chain_activated", 1, activated);
        ClientCard hiddenMove = Make(777, 1, CardLocation.Hand, 1, 8);
        BrainState.NoteMove(duel, hiddenMove, 1, (int)CardLocation.Deck, 1, (int)CardLocation.Hand);
        hiddenMove.SetId(778);
        hiddenMove.Position = 1; // 以后公开不能倒填到当时未知的事件。
        string initial = BrainState.Capture(duel);
        foreach (string secret in new string[] { "SECRET_", "FUTURE_REVEAL", "\"code\":203", "\"code\":205", "\"code\":777", "\"code\":778", "\"code\":888", "\"code\":889", "\"code\":890" })
            Require(!initial.Contains(secret), "Hidden identity leaked: " + secret);
        using (JsonDocument parsed = JsonDocument.Parse(initial))
        {
            JsonElement own = parsed.RootElement.GetProperty("players")[0];
            JsonElement enemy = parsed.RootElement.GetProperty("players")[1];
            JsonElement dynamicCard = own.GetProperty("zones").GetProperty("monster")[0];
            Require(dynamicCard.GetProperty("attack").GetInt32() == 2300 && dynamicCard.GetProperty("disabled").GetBoolean(), "Dynamic query values missing");
            Require(dynamicCard.GetProperty("counters")[0].GetProperty("count").GetInt32() == 3, "Counter query missing");
            Require(enemy.GetProperty("counts").GetProperty("hand").GetInt32() == 4 && enemy.GetProperty("zones").GetProperty("hand").GetArrayLength() == 0, "Opponent hand count/visibility wrong");
            Require(own.GetProperty("zones").GetProperty("banished")[0].GetProperty("known").GetBoolean(), "Own legally known banished card missing");
        }
        monster.ForgetObservedState();
        Require(monster.ObservedQueryFlags == 0 && !monster.CountersKnown && monster.Counters.Count == 0, "Old query values survived a zone/visibility reset");
        UpdateMonster(monster, duel);
        duel.Fields[0].LifePoints = 6500;
        Require(BrainState.Capture(duel).Contains("\"delta\":-1500"), "LP delta missing");
        for (int i = 0; i < 20; ++i)
            BrainState.Note(duel, "draw", 1);
        using (JsonDocument history = JsonDocument.Parse(BrainState.Capture(duel)))
            Require(history.RootElement.GetProperty("events").GetArrayLength() == 12, "Event history not bounded");
        using (JsonDocument another = JsonDocument.Parse(BrainState.Capture(NewDuel())))
            Require(another.RootElement.GetProperty("events").GetArrayLength() == 0, "Duel history mixed");
        BrainState.Reset(duel);
        using (JsonDocument reset = JsonDocument.Parse(BrainState.Capture(duel)))
            Require(reset.RootElement.GetProperty("event_seq").GetInt32() == 0, "New game history not reset");
        BrainState.Note(duel, "chain_activated", 1, activated);
        MaiBotBrain.NoteCurrent(new StateProbeExecutor(duel), null);
        int idle = MaiBotBrain.AskIdleChoice(new List<string> { "召唤合成卡", "结束回合" }, true);
        IList<ClientCard> selected = MaiBotBrain.AskCardSelection(new List<ClientCard> { first, second }, 2, 2, 0, false, false, duel);
        int yesno = MaiBotBrain.AskSimpleChoice("select_yesno", new List<string> { "发动", "不发动" }, duel);
        ClientCard target = MaiBotBrain.PickDisableTarget(new List<ClientCard> { opponent, duel.Fields[1].MonsterZone[1] }, first, duel);
        int chain = MaiBotBrain.AskChainChoice(new List<ClientCard> { Make(14558127, 0, CardLocation.Hand, 2, 8), Make(97268402, 0, CardLocation.Hand, 3, 8) }, new List<int> { -1, -1 }, duel);
        Require(idle == 1 && yesno == 1 && target == opponent && chain == 0 && selected != null && selected.Select(card => card.Id).SequenceEqual(new int[] { 101, 107 }), "Five real question entry points did not round trip");
        // Exercise the real packet handler and inspect its wire response. Description IDs
        // are deliberately large: sending one instead of a zero-based index caused MSG_RETRY.
        for (int choice = 1; choice <= 3; ++choice)
        {
            using (TcpListener listener = new TcpListener(IPAddress.Loopback, 0))
            {
                listener.Start();
                using (Socket sender = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp))
                {
                    sender.Connect(listener.LocalEndpoint);
                    using (Socket receiver = listener.AcceptSocket())
                    using (NetworkStream wire = new NetworkStream(receiver, false))
                    using (BinaryReader response = new BinaryReader(wire))
                    {
                        receiver.ReceiveTimeout = 5000;
                        YGOClient connection = new YGOClient(new NetworkClient(sender));
                        GameBehavior behavior = (GameBehavior)RuntimeHelpers.GetUninitializedObject(typeof(GameBehavior));
                        typeof(GameBehavior).GetField("<Connection>k__BackingField", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(behavior, connection);
                        typeof(GameBehavior).GetField("_duel", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(behavior, duel);
                        using (MemoryStream packet = new MemoryStream())
                        {
                            BinaryWriter writer = new BinaryWriter(packet);
                            writer.Write((byte)0); writer.Write((byte)3);
                            writer.Write(404976096); writer.Write(404976097); writer.Write(404976098);
                            packet.Position = 0;
                            typeof(GameBehavior).GetMethod("OnSelectOption", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(behavior, new object[] { new BinaryReader(packet) });
                        }
                        Require(response.ReadUInt16() == 5 && response.ReadByte() == (byte)CtosMessage.Response, "Invalid option response framing");
                        Require(response.ReadInt32() == choice - 1, "Option response must contain zero-based index, not description ID");
                        connection.Close();
                    }
                }
            }
        }
        // Send actual EffectYn packets; the questioned card must survive into the model prompt.
        // Cases cover two effects of one monster and a generic trigger in the graveyard.
        for (int sample = 0; sample < 3; ++sample)
        {
            int code = sample < 2 ? 102 : 104;
            int description = sample < 2 ? (102 << 4) + sample : 221;
            int expectedResponse = sample == 1 ? 0 : 1;
            using (TcpListener listener = new TcpListener(IPAddress.Loopback, 0))
            {
                listener.Start();
                using (Socket sender = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp))
                {
                    sender.Connect(listener.LocalEndpoint);
                    using (Socket receiver = listener.AcceptSocket())
                    using (NetworkStream wire = new NetworkStream(receiver, false))
                    using (BinaryReader response = new BinaryReader(wire))
                    {
                        receiver.ReceiveTimeout = 5000;
                        YGOClient connection = new YGOClient(new NetworkClient(sender));
                        GameBehavior behavior = (GameBehavior)RuntimeHelpers.GetUninitializedObject(typeof(GameBehavior));
                        typeof(GameBehavior).GetField("<Connection>k__BackingField", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(behavior, connection);
                        typeof(GameBehavior).GetField("_duel", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(behavior, duel);
                        using (MemoryStream packet = new MemoryStream())
                        {
                            BinaryWriter writer = new BinaryWriter(packet);
                            writer.Write((byte)0); writer.Write(code); writer.Write((byte)(duel.IsFirst ? 0 : 1));
                            writer.Write((byte)(sample < 2 ? CardLocation.MonsterZone : CardLocation.Grave));
                            writer.Write((byte)0); writer.Write((byte)0); writer.Write(description);
                            packet.Position = 0;
                            typeof(GameBehavior).GetMethod("OnSelectEffectYn", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(behavior, new object[] { new BinaryReader(packet) });
                        }
                        Require(response.ReadUInt16() == 5 && response.ReadByte() == (byte)CtosMessage.Response, "Invalid effect response framing");
                        Require(response.ReadInt32() == expectedResponse, "Effect choice was not encoded as yes/no");
                        connection.Close();
                    }
                }
            }
        }
        // Resolve CL2 while a different CL3 still exists: source must come from the
        // solving index, never from the last activation. Then clear the index to
        // ensure a later discard does not inherit the previous source.
        duel.CurrentChain.Add(monster);
        duel.CurrentChainInfo.Add(new ChainInfo(monster, 0, 102 << 4));
        duel.CurrentChain.Add(duel.Fields[0].SpellZone[0]);
        duel.CurrentChainInfo.Add(new ChainInfo(duel.Fields[0].SpellZone[0], 0, 103 << 4));
        duel.SolvingChainIndex = 2;
        List<ClientCard> deckCandidates = new List<ClientCard>();
        for (int i = 0; i < 25; ++i)
        {
            duel.Fields[0].Deck[i].SetId(1001 + i);
            duel.Fields[0].Deck[i].Controller = 0;
            deckCandidates.Add(duel.Fields[0].Deck[i]);
        }
        IList<ClientCard> millPick = MaiBotBrain.AskCardSelection(deckCandidates.Take(2).ToList(), 1, 1, HintMsg.ToGrave, false, false, duel);
        Require(millPick != null && millPick.Count == 1 && millPick[0].Id == 1002, "Deck mill choice did not round trip");
        duel.SolvingChainIndex = 0;
        IList<ClientCard> discardPick = MaiBotBrain.AskCardSelection(new List<ClientCard> { first, second }, 1, 1, HintMsg.Discard, false, false, duel);
        Require(discardPick != null && discardPick.Count == 1 && discardPick[0].Id == 101, "Discard choice did not round trip");
        duel.SolvingChainIndex = 2;
        IList<ClientCard> largePick = MaiBotBrain.AskCardSelection(deckCandidates, 1, 1, HintMsg.ToGrave, false, false, duel);
        Require(largePick != null && largePick.Count == 1 && largePick[0].Id == 1025, "Candidate after first twenty was not selectable");
        string loaded = typeof(MaiBotBrain).Assembly.Location;
        string hash = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(loaded))).ToLowerInvariant();
        Console.WriteLine("STATE_CONTRACT_RESULT=" + JsonSerializer.Serialize(new { success = true, windbot_sha256 = hash, questions = 14, option_wire_responses = new int[] { 0, 1, 2 }, effect_wire_responses = new int[] { 1, 0, 1 }, selection_context = true, large_candidate_count = 25, selection_context_reset = true, snapshot_version = 1, synthetic_card_cache = true, redaction = true, dynamic_queries = true, counters = true, history_bounded = true, history_isolated = true, history_reset = true, no_retroactive_reveal = true, lp_delta = true }));
        return 0;
    }
}
