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
    internal int ScriptCalls;
    internal int TurnOrderScriptCalls;
    internal StateProbeExecutor(Duel duel) : base(null, duel) { }
    public override bool OnSelectHand() { TurnOrderScriptCalls++; return false; }
}

internal static class Program
{
    private static List<Dictionary<string, object>> LedgerPackets;
    private static GameBehavior LifecycleBehavior(Duel duel)
    {
        GameBehavior behavior = (GameBehavior)RuntimeHelpers.GetUninitializedObject(typeof(GameBehavior));
        Action<string, object> set = (name, value) => typeof(GameBehavior).GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).SetValue(behavior, value);
        set("<Game>k__BackingField", RuntimeHelpers.GetUninitializedObject(typeof(GameClient)));
        set("<Deck>k__BackingField", new Deck());
        set("_room", new Room { Position = 0 });
        set("_duel", duel);
        GameAI ai = ProbeAI(duel, out StateProbeExecutor executor);
        foreach (string name in new[] { "m_selector", "m_position", "m_attributes", "m_races" })
        {
            FieldInfo field = typeof(GameAI).GetField(name, BindingFlags.Instance | BindingFlags.NonPublic);
            field.SetValue(ai, Activator.CreateInstance(typeof(List<>).MakeGenericType(field.FieldType.GetGenericArguments())));
        }
        typeof(GameAI).GetField("_attackersWithInvalidPreselectedTarget", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(ai, new HashSet<ClientCard>());
        set("_ai", ai);
        set("_packets", new Dictionary<StocMessage, Action<BinaryReader>>());
        set("_messages", new Dictionary<GameMessage, Action<BinaryReader>>());
        typeof(GameBehavior).GetMethod("RegisterPackets", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(behavior, null);
        return behavior;
    }

    private static void GamePacket(GameBehavior behavior, GameMessage message, Action<BinaryWriter> body)
    {
        using (MemoryStream stream = new MemoryStream())
        {
            BinaryWriter writer = new BinaryWriter(stream);
            writer.Write((byte)StocMessage.GameMsg); writer.Write((byte)message); body(writer);
            if (LedgerPackets != null)
                LedgerPackets.Add(new Dictionary<string, object> { { "message", message.ToString() }, { "hex", Convert.ToHexString(stream.ToArray()).ToLowerInvariant() } });
            stream.Position = 0;
            behavior.OnPacket(new BinaryReader(stream));
            Require(stream.Position == stream.Length, "Lifecycle packet not consumed: " + message);
        }
    }

    private static void ChainingPacket(GameBehavior behavior, Duel duel, ClientCard card, int link,
        int? description = null, int? triggerLocation = null, int? triggerSequence = null, int? rawCode = null)
    {
        GamePacket(behavior, GameMessage.Chaining, writer => {
            byte player = (byte)(duel.IsFirst ? card.Controller : 1 - card.Controller);
            writer.Write(rawCode ?? card.Id); writer.Write(player); writer.Write((byte)card.Location);
            writer.Write((byte)card.Sequence); writer.Write((byte)0);
            writer.Write(player); writer.Write((byte)(triggerLocation ?? (int)card.Location)); writer.Write((byte)(triggerSequence ?? card.Sequence));
            writer.Write(description ?? (card.Id << 4)); writer.Write((byte)link);
        });
    }

    private static JsonElement LedgerState(Duel duel)
    {
        using JsonDocument document = JsonDocument.Parse(BrainState.Capture(duel));
        return document.RootElement.Clone();
    }

    private static void EffectLedgerLifecycle(string output)
    {
        LedgerPackets = new List<Dictionary<string, object>>();
        Dictionary<string, JsonElement> snapshots = new Dictionary<string, JsonElement>();
        Duel duel = NewDuel(); duel.IsFirst = false;
        GameBehavior behavior = LifecycleBehavior(duel);
        ClientCard own = Make(102, 0, CardLocation.MonsterZone, 0);
        ClientCard opponent = Make(202, 1, CardLocation.Hand, 0, 8);
        duel.Fields[0].MonsterZone[0] = own;
        duel.Fields[1].Hand.Clear(); duel.Fields[1].Hand.Add(opponent);
        duel.Fields[1].Hand.Add(Make(888, 1, CardLocation.Hand, 1, 8));
        Func<JsonElement> ledger = () => LedgerState(duel).GetProperty("turn_effects");
        Action freshTurn = () => GamePacket(behavior, GameMessage.NewTurn, w => w.Write((byte)1));
        Action end = () => GamePacket(behavior, GameMessage.ChainEnd, _ => { });
        Action<int> confirm = i => GamePacket(behavior, GameMessage.Chained, w => w.Write((byte)i));
        Action<int> solve = i => {
            GamePacket(behavior, GameMessage.ChainSolving, w => w.Write((byte)i));
            GamePacket(behavior, GameMessage.ChainSolved, w => w.Write((byte)i));
        };
        Require(!ledger().GetProperty("complete").GetBoolean(), "Mid-turn ledger guessed complete history");
        snapshots["mid_turn_unknown"] = LedgerState(duel);
        freshTurn();
        Require(ledger().GetProperty("complete").GetBoolean(), "NEW_TURN did not start an observed ledger");
        end();
        Require(!ledger().GetProperty("complete").GetBoolean(), "Unobserved entire chain was treated as complete");
        snapshots["empty_chain_end_unknown"] = LedgerState(duel);
        freshTurn();
        ChainingPacket(behavior, duel, own, 1, (102 << 4) + 1, (int)CardLocation.Grave, 3, 103);
        JsonElement first = ledger().GetProperty("entries")[0];
        Require(first.GetProperty("code").GetInt32() == 103 && first.GetProperty("description").GetInt32() == (102 << 4) + 1,
            "Ledger identity came from cached card instead of public CHAINING");
        Require(first.GetProperty("location").GetInt32() == 16 && first.GetProperty("sequence").GetInt32() == 3,
            "Ledger used current position instead of activation trigger position");
        Require(first.GetProperty("player").GetInt32() == 0 && first.GetProperty("status").GetString() == "activated"
            && !first.GetProperty("chained").GetBoolean(), "Public activation lifecycle/seat mapping incorrect");
        confirm(1);
        ChainingPacket(behavior, duel, opponent, 2); confirm(2);
        Require(ledger().GetProperty("entries")[1].GetProperty("player").GetInt32() == 1, "Opponent public effect missing");
        own.SetId(777); own.Sequence = 4;
        solve(2); solve(1); end();
        own.SetId(102); own.Sequence = 0;
        long firstId = first.GetProperty("id").GetInt64(), firstChain = first.GetProperty("chain_id").GetInt64();
        Require(ledger().GetProperty("complete").GetBoolean(), "Valid chain ledger incomplete");
        Require(ledger().GetProperty("entries")[0].GetProperty("code").GetInt32() == 103, "Mutable card rewrote historical identity");
        for (int i = 0; i < 30; ++i)
            GamePacket(behavior, GameMessage.NewPhase, w => w.Write((short)DuelPhase.Main1));
        snapshots["resolved_after_30_events"] = LedgerState(duel);
        Require(snapshots["resolved_after_30_events"].GetProperty("events").GetArrayLength() == 12
            && ledger().GetProperty("entries").GetArrayLength() == 2, "Ledger was truncated with mixed events");
        string publicLedger = ledger().GetRawText();
        Require(!publicLedger.Contains("888") && !publicLedger.Contains("SECRET_HAND") && !publicLedger.Contains("777"), "Ledger leaked an unannounced hidden or later card");

        ChainingPacket(behavior, duel, own, 1); confirm(1);
        GamePacket(behavior, GameMessage.ChainNegated, w => w.Write((byte)1)); end();
        JsonElement negated = ledger().GetProperty("entries")[2];
        Require(negated.GetProperty("chain_id").GetInt64() > firstChain && negated.GetProperty("chain_index").GetInt32() == 1,
            "Different chains reused the same chain identity");
        Require(negated.GetProperty("activation_negated").GetBoolean() && !negated.GetProperty("effect_negated").GetBoolean()
            && !negated.GetProperty("resolved").GetBoolean() && ledger().GetProperty("complete").GetBoolean(), "Activation negation was confused with effect negation or success");
        ChainingPacket(behavior, duel, opponent, 1); confirm(1);
        GamePacket(behavior, GameMessage.ChainDisabled, w => w.Write((byte)1)); solve(1); end();
        JsonElement disabled = ledger().GetProperty("entries")[3];
        Require(disabled.GetProperty("effect_negated").GetBoolean() && !disabled.GetProperty("activation_negated").GetBoolean()
            && disabled.GetProperty("resolved").GetBoolean() && disabled.GetProperty("status").GetString() == "effect_negated", "Resolved status erased effect negation");
        snapshots["both_negation_types"] = LedgerState(duel);

        ChainingPacket(behavior, duel, own, 1); confirm(1); end();
        Require(!ledger().GetProperty("complete").GetBoolean()
            && ledger().GetProperty("entries")[4].GetProperty("status").GetString() == "unknown", "CHAIN_END invented a result for an unfinished link");
        snapshots["unfinished_unknown"] = LedgerState(duel);
        freshTurn();
        Require(ledger().GetProperty("complete").GetBoolean() && ledger().GetProperty("entries").GetArrayLength() == 0, "NEW_TURN retained old entries");
        ChainingPacket(behavior, duel, own, 1); confirm(1); solve(1); end();
        Require(ledger().GetProperty("entries")[0].GetProperty("id").GetInt64() > firstId, "Entry id was reused across turns");
        ChainingPacket(behavior, duel, own, 1);
        ChainingPacket(behavior, duel, own, 1);
        Require(!ledger().GetProperty("complete").GetBoolean() && ledger().GetProperty("entries").GetArrayLength() == 2, "Duplicate CHAINING silently counted twice");
        end(); freshTurn();
        GamePacket(behavior, GameMessage.ChainSolved, w => w.Write((byte)1));
        Require(!ledger().GetProperty("complete").GetBoolean() && ledger().GetProperty("entries").GetArrayLength() == 0, "Unknown link was attached to a previous chain");
        freshTurn(); ChainingPacket(behavior, duel, own, 0);
        Require(!ledger().GetProperty("complete").GetBoolean(), "Zero chain index accepted");
        end(); freshTurn();
        TurnEffectLedger.Chaining(duel, -1, 0, 102, 0, 4, 0);
        Require(!ledger().GetProperty("complete").GetBoolean(), "Negative chain index accepted");
        freshTurn(); ChainingPacket(behavior, duel, own, 1); confirm(1);
        GamePacket(behavior, GameMessage.ReloadField, _ => { });
        Require(!ledger().GetProperty("complete").GetBoolean()
            && ledger().GetProperty("entries")[0].GetProperty("status").GetString() == "unknown", "Reload guessed continuity");
        snapshots["reload_unknown"] = LedgerState(duel);
        end(); freshTurn();
        // The source was publicly announced, but its local card object is missing.
        ClientCard absent = Make(104, 0, CardLocation.Grave, 55);
        ChainingPacket(behavior, duel, absent, 1);
        Require(!ledger().GetProperty("complete").GetBoolean()
            && ledger().GetProperty("entries")[0].GetProperty("code").GetInt32() == 104, "Missing client card lost its public source or crashed");
        snapshots["missing_local_source"] = LedgerState(duel);
        end(); freshTurn();
        for (int i = 0; i < TurnEffectLedger.MaxEntries + 1; ++i)
        {
            ChainingPacket(behavior, duel, own, 1); confirm(1); solve(1); end();
        }
        Require(ledger().GetProperty("entries").GetArrayLength() == 512 && ledger().GetProperty("overflow").GetBoolean()
            && !ledger().GetProperty("complete").GetBoolean(), "Ledger silently truncated or exceeded cap");
        snapshots["overflow_explicit"] = LedgerState(duel);
        freshTurn();
        Require(ledger().GetProperty("complete").GetBoolean() && !ledger().GetProperty("overflow").GetBoolean(), "New turn failed to reset overflow");
        ChainingPacket(behavior, duel, own, 1); confirm(1); solve(1); end();
        GamePacket(behavior, GameMessage.Start, w => {
            w.Write((byte)0); w.Write((byte)5); w.Write(8000); w.Write(8000);
            w.Write((short)40); w.Write((short)15); w.Write((short)40); w.Write((short)15);
        });
        Require(!ledger().GetProperty("complete").GetBoolean() && ledger().GetProperty("entries").GetArrayLength() == 0, "START retained a previous game's ledger");
        snapshots["start_reset"] = LedgerState(duel);
        File.WriteAllText(output, JsonSerializer.Serialize(new { passed = true, packets = LedgerPackets, snapshots }));
        LedgerPackets = null;
    }

    private static void ActivationLifecycle(Duel duel)
    {
        GameBehavior behavior = LifecycleBehavior(duel);
        GamePacket(behavior, GameMessage.ChainEnd, _ => { });
        IList<ClientCard> choices = new List<ClientCard> { duel.Fields[1].Graveyard[0] };
        Action select = () => Require(MaiBotBrain.AskCardSelection(choices, 1, 1, 503, false, false, duel)?.Count == 1, "Activation-source choice failed");
        ClientCard monster = duel.Fields[0].MonsterZone[0];
        ChainingPacket(behavior, duel, monster, 1);
        Require(duel.GetCurrentActivatingChainInfo()?.ActivateId == 102, "CHAINING did not bind activation source");
        select(); select(); // Paying/selecting twice must retain the same pending source.
        GamePacket(behavior, GameMessage.Chained, w => w.Write((byte)1));
        Require(duel.ActivatingChainIndex == 0 && duel.LastChainPlayer == 0, "CHAINED did not clear activation source");
        select(); // LastChainPlayer/card still exist, but are no longer a source.
        ChainingPacket(behavior, duel, duel.Fields[0].SpellZone[0], 2);
        GamePacket(behavior, GameMessage.Chained, w => w.Write((byte)2));
        ChainingPacket(behavior, duel, duel.Fields[0].Hand[1], 3);
        select();
        GamePacket(behavior, GameMessage.ChainSolving, w => w.Write((byte)2));
        Require(duel.ActivatingChainIndex == 0, "CHAIN_SOLVING retained pending activation");
        select(); // CL2 is resolving while a different CL3 is the last list entry.
        GamePacket(behavior, GameMessage.ChainEnd, _ => { });
        Require(duel.ActivatingChainIndex == 0 && duel.SolvingChainIndex == 0, "CHAIN_END leaked source");
        select();
        ChainingPacket(behavior, duel, monster, 3); // Invalid link number must not be trusted.
        Require(duel.GetCurrentActivatingChainInfo() == null, "Mismatched chain number guessed a source");
        select();
        GamePacket(behavior, GameMessage.ChainEnd, _ => { });

        // Use real START/NEW_TURN/NEW_PHASE handlers without changing prompt fixture counts.
        Duel fresh = NewDuel(); fresh.IsFirst = true;
        GameBehavior reset = LifecycleBehavior(fresh);
        fresh.Fields[0].MonsterZone[0] = Make(102, 0, CardLocation.MonsterZone, 0);
        ChainingPacket(reset, fresh, fresh.Fields[0].MonsterZone[0], 1);
        GamePacket(reset, GameMessage.NewTurn, w => w.Write((byte)1));
        Require(fresh.ActivatingChainIndex == 0, "NEW_TURN leaked activation");
        GamePacket(reset, GameMessage.ChainEnd, _ => { });
        ChainingPacket(reset, fresh, fresh.Fields[0].MonsterZone[0], 1);
        GamePacket(reset, GameMessage.NewPhase, w => w.Write((short)DuelPhase.Main1));
        Require(fresh.ActivatingChainIndex == 0, "NEW_PHASE leaked activation");
        GamePacket(reset, GameMessage.ChainEnd, _ => { });
        ChainingPacket(reset, fresh, fresh.Fields[0].MonsterZone[0], 1);
        GamePacket(reset, GameMessage.Start, w => {
            w.Write((byte)0); w.Write((byte)5); w.Write(8000); w.Write(8000);
            w.Write((short)40); w.Write((short)15); w.Write((short)40); w.Write((short)15);
        });
        Require(fresh.ActivatingChainIndex == 0 && fresh.CurrentChainInfo.Count == 0, "START leaked prior-game activation");
    }

    private static void DrollLifecycle()
    {
        Duel duel = NewDuel(); duel.IsFirst = true;
        GameBehavior behavior = LifecycleBehavior(duel);
        Action<bool, bool> check = (complete, active) => {
            using JsonDocument state = JsonDocument.Parse(BrainState.Capture(duel));
            JsonElement facts = state.RootElement.GetProperty("turn_facts");
            Require(facts.GetProperty("turn").GetInt32() == duel.Turn, "Droll turn mismatch");
            Require(facts.GetProperty("complete").GetBoolean() == complete, "Droll completeness mismatch");
            Require(facts.GetProperty("droll_active").GetBoolean() == active, "Droll lock mismatch");
        };
        check(false, false); // A reconstructed mid-turn snapshot has no complete history.
        GamePacket(behavior, GameMessage.NewTurn, w => w.Write((byte)0));
        check(true, false);
        foreach (int code in new[] { 94145021, 94145022 })
        {
            duel.Fields[1].Graveyard.Clear();
            ClientCard droll = Make(code, 1, CardLocation.Grave, 0);
            duel.Fields[1].Graveyard.Add(droll);
            foreach (GameMessage invalidation in new[] { GameMessage.ChainNegated, GameMessage.ChainDisabled })
            {
                ChainingPacket(behavior, duel, droll, 1);
                check(true, false); // Merely activated is not active.
                GamePacket(behavior, GameMessage.Chained, w => w.Write((byte)1));
                GamePacket(behavior, invalidation, w => w.Write((byte)1));
                GamePacket(behavior, GameMessage.ChainSolving, w => w.Write((byte)1));
                GamePacket(behavior, GameMessage.ChainSolved, w => w.Write((byte)1));
                check(true, false);
                GamePacket(behavior, GameMessage.ChainEnd, _ => { });
            }
            ChainingPacket(behavior, duel, droll, 1);
            GamePacket(behavior, GameMessage.Chained, w => w.Write((byte)1));
            GamePacket(behavior, GameMessage.ChainSolving, w => w.Write((byte)1));
            check(true, false);
            GamePacket(behavior, GameMessage.ChainSolved, w => w.Write((byte)1));
            check(true, true);
            GamePacket(behavior, GameMessage.ChainEnd, _ => { });
            for (int i = 0; i < 20; i++) BrainState.Note(duel, "new_phase", 0);
            check(true, true); // The original event has left the 12-entry window.
            GamePacket(behavior, GameMessage.NewTurn, w => w.Write((byte)1));
            check(true, false);
        }
        GamePacket(behavior, GameMessage.ChainSolved, w => w.Write((byte)9));
        check(false, false); // Corrupt/missing chain context never proves no lock.
        GamePacket(behavior, GameMessage.NewTurn, w => w.Write((byte)0));
        duel.CurrentChainInfo.Add(new ChainInfo(Make(0, 1, CardLocation.Grave, 0)));
        GamePacket(behavior, GameMessage.ChainSolved, w => w.Write((byte)1));
        check(false, false); // A publicly unresolved identity is not evidence of no Droll.
        BrainState.Reset(duel); check(false, false);
    }

    private static void IdentityLifecycle()
    {
        Duel duel = NewDuel(); duel.IsFirst = true;
        GameBehavior behavior = LifecycleBehavior(duel);
        ClientCard card = Make(102, 0, CardLocation.MonsterZone, 0);
        duel.Fields[0].MonsterZone[0] = card;
        Action<int, int> query = (attribute, race) => {
            using MemoryStream stream = new MemoryStream();
            using BinaryWriter writer = new BinaryWriter(stream, Encoding.UTF8, true);
            writer.Write((int)(Query.Attribute | Query.Race));
            writer.Write(attribute); writer.Write(race); stream.Position = 0;
            card.Update(new BinaryReader(stream), duel);
            Require(stream.Position == stream.Length, "Identity query not consumed");
        };
        Func<int, string, JsonElement> snapshot = (side, zone) => {
            using JsonDocument state = JsonDocument.Parse(BrainState.Capture(duel));
            return state.RootElement.GetProperty("players")[side].GetProperty("zones").GetProperty(zone)[0].Clone();
        };
        Action<JsonElement> unknown = value => {
            Require(value.GetProperty("attribute").ValueKind == JsonValueKind.Null
                && value.GetProperty("race").ValueKind == JsonValueKind.Null,
                "Unqueried/zero identity was replaced by static or stale values");
        };
        // Synthetic NamedCard has Earth/Warrior, but it is not a current protocol query.
        unknown(snapshot(0, "monster"));
        query(0x30, 0x2001);
        JsonElement composite = snapshot(0, "monster");
        Require(composite.GetProperty("attribute").GetUInt32() == 0x30
            && composite.GetProperty("race").GetUInt32() == 0x2001, "Composite identity lost bits");
        query(0x10, unchecked((int)0x80002000));
        Require(snapshot(0, "monster").GetProperty("race").GetUInt32() == 0x80002000,
            "Unsigned race mask changed on transport");
        query(0, 0); unknown(snapshot(0, "monster"));
        query(0x30, 0x2001);
        GamePacket(behavior, GameMessage.Move, w => {
            w.Write(102); w.Write((byte)0); w.Write((byte)CardLocation.MonsterZone); w.Write((byte)0); w.Write((byte)1);
            w.Write((byte)0); w.Write((byte)CardLocation.Grave); w.Write((byte)0); w.Write((byte)1); w.Write(0);
        });
        Require(card.ObservedQueryFlags == 0, "Real MOVE retained identity query flags");
        unknown(snapshot(0, "grave"));
        query(8, 0x2000);
        Require(snapshot(0, "grave").GetProperty("attribute").GetUInt32() == 8,
            "Fresh grave query did not replace old field attributes");
        // Opponent face-down cards must not leak even a freshly queried identity.
        card = Make(202, 1, CardLocation.MonsterZone, 0);
        duel.Fields[1].MonsterZone[0] = card;
        query(0x30, 0x2001);
        GamePacket(behavior, GameMessage.PosChange, w => {
            w.Write(202); w.Write((byte)1); w.Write((byte)CardLocation.MonsterZone);
            w.Write((byte)0); w.Write((byte)1); w.Write((byte)8);
        });
        Require(card.ObservedQueryFlags == 0, "Real POS_CHANGE retained public identity query flags");
        query(0x30, 0x2001);
        JsonElement hidden = snapshot(1, "monster");
        Require(!hidden.GetProperty("known").GetBoolean()
            && !hidden.TryGetProperty("attribute", out _) && !hidden.TryGetProperty("race", out _),
            "Hidden opponent identity leaked");
    }

    private static int PositionPacket(Duel duel, int cardId, int positions)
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
                        writer.Write((byte)0); writer.Write(cardId); writer.Write((byte)positions);
                        packet.Position = 0;
                        typeof(GameBehavior).GetMethod("OnSelectPosition", BindingFlags.Instance | BindingFlags.NonPublic)
                            .Invoke(behavior, new object[] { new BinaryReader(packet) });
                        Require(packet.Position == packet.Length, "Position packet was not completely consumed");
                    }
                    Require(response.ReadUInt16() == 5 && response.ReadByte() == (byte)CtosMessage.Response, "Invalid position response framing");
                    int result = response.ReadInt32();
                    connection.Close();
                    return result;
                }
            }
        }
    }

    private static byte[] SelectionPacket(Duel duel)
    {
        duel.Fields[0].MonsterZone[0] = Make(101, 0, CardLocation.MonsterZone, 0);
        duel.Fields[1].MonsterZone[1] = Make(202, 1, CardLocation.MonsterZone, 1);
        duel.Fields[1].MonsterZone[3] = Make(202, 1, CardLocation.MonsterZone, 3);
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
                    typeof(GameBehavior).GetField("_select_hint", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(behavior, 505);
                    using (MemoryStream packet = new MemoryStream())
                    {
                        BinaryWriter writer = new BinaryWriter(packet);
                        writer.Write((byte)0); writer.Write((byte)0); writer.Write((byte)1); writer.Write((byte)1); writer.Write((byte)3);
                        foreach (int[] entry in new int[][] { new int[] {101,0,0}, new int[] {202,1,1}, new int[] {202,1,3} })
                        {
                            writer.Write(entry[0]); writer.Write((byte)(duel.IsFirst ? entry[1] : 1-entry[1]));
                            writer.Write((byte)CardLocation.MonsterZone); writer.Write((byte)entry[2]); writer.Write((byte)1);
                        }
                        packet.Position = 0;
                        Func<IList<ClientCard>,int,int,int,bool,IList<ClientCard>> script = (cards,min,max,hint,cancelable) => new List<ClientCard> {cards[2]};
                        typeof(GameBehavior).GetMethod("InternalOnSelectCard", BindingFlags.Instance | BindingFlags.NonPublic)
                            .Invoke(behavior, new object[] {new BinaryReader(packet),script,false});
                    }
                    int length=response.ReadUInt16();
                    Require(response.ReadByte()==(byte)CtosMessage.Response,"Invalid selection framing");
                    byte[] result=response.ReadBytes(length-1);connection.Close();return result;
                }
            }
        }
    }

    private static int TurnOrderPacket(Duel duel, out StateProbeExecutor executor)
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
                    receiver.ReceiveTimeout = 7000;
                    YGOClient connection = new YGOClient(new NetworkClient(sender));
                    GameBehavior behavior = (GameBehavior)RuntimeHelpers.GetUninitializedObject(typeof(GameBehavior));
                    typeof(GameBehavior).GetField("<Connection>k__BackingField", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(behavior, connection);
                    typeof(GameBehavior).GetField("_duel", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(behavior, duel);
                    typeof(GameBehavior).GetField("_ai", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(behavior, ProbeAI(duel, out executor));
                    using (MemoryStream packet = new MemoryStream())
                        typeof(GameBehavior).GetMethod("OnSelectTp", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(behavior, new object[] { new BinaryReader(packet) });
                    // YGOClient.Send(CtosMessage,int) writes a four-byte value,
                    // including when OnSelectTp passes a byte expression.
                    Require(response.ReadUInt16() == 5 && response.ReadByte() == (byte)CtosMessage.TpResult, "Invalid turn-order response framing");
                    int result = response.ReadInt32();
                    connection.Close();
                    return result;
                }
            }
        }
    }

    private static byte[] SortChainPacket(Duel duel, params int[][] entries)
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
                        writer.Write((byte)0); writer.Write((byte)entries.Length);
                        foreach (int[] entry in entries)
                        {
                            writer.Write(entry[0]); writer.Write((byte)(duel.IsFirst ? 0 : 1));
                            writer.Write((byte)entry[1]); writer.Write((byte)entry[2]);
                        }
                        packet.Position = 0;
                        typeof(GameBehavior).GetMethod("OnChainSorting", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(behavior, new object[] { new BinaryReader(packet) });
                        Require(packet.Position == packet.Length, "Sort-chain packet entries were not consumed");
                    }
                    int length = response.ReadUInt16();
                    Require(response.ReadByte() == (byte)CtosMessage.Response, "Invalid sort-chain response framing");
                    byte[] payload = response.ReadBytes(length - 1);
                    Require(payload.Length == length - 1, "Incomplete sort-chain response");
                    connection.Close();
                    return payload;
                }
            }
        }
    }

    private static GameAI ProbeAI(Duel duel, out StateProbeExecutor executor)
    {
        GameAI ai = (GameAI)RuntimeHelpers.GetUninitializedObject(typeof(GameAI));
        typeof(GameAI).GetField("<Duel>k__BackingField", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(ai, duel);
        typeof(GameAI).GetField("_activatedCards", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(ai, new Dictionary<int, int>());
        Dialogs dialogs = (Dialogs)RuntimeHelpers.GetUninitializedObject(typeof(Dialogs));
        typeof(Dialogs).GetField("_game", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(dialogs, RuntimeHelpers.GetUninitializedObject(typeof(GameClient)));
        typeof(GameAI).GetField("_dialogs", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(ai, dialogs);
        StateProbeExecutor rules = new StateProbeExecutor(duel);
        rules.Executors.Add(new CardExecutor(ExecutorType.Activate, -1, () => { rules.ScriptCalls++; return true; }));
        ai.Executor = rules; executor = rules;
        MaiBotBrain.NoteCurrent(rules, null);
        return ai;
    }

    private static void BrainSetting(string name, object value)
    {
        typeof(MaiBotBrain).GetField(name, BindingFlags.Static | BindingFlags.NonPublic).SetValue(null, value);
    }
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
                writer.Write((int)(Query.Level | Query.Attribute | Query.Race | Query.Attack | Query.Defence | Query.OverlayCard | Query.Counters | Query.Status));
                writer.Write(4);
                writer.Write(0x30); // Protocol LIGHT | DARK, deliberately different from static EARTH.
                writer.Write(0x2001); // Protocol WARRIOR | DRAGON.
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
        Duel pregame = new Duel();
        Require(TurnOrderPacket(pregame, out StateProbeExecutor firstRules) == 1 && firstRules.TurnOrderScriptCalls == 0, "LLM first choice not sent to server");
        Require(TurnOrderPacket(pregame, out StateProbeExecutor secondRules) == 0 && secondRules.TurnOrderScriptCalls == 0, "LLM second choice not sent to server");
        BrainSetting("_timeoutMs", 400);
        Require(TurnOrderPacket(pregame, out StateProbeExecutor missingRules) == 0 && missingRules.TurnOrderScriptCalls == 1, "Pregame model failure did not fall back");
        Require(TurnOrderPacket(pregame, out StateProbeExecutor invalidRules) == 0 && invalidRules.TurnOrderScriptCalls == 1, "Invalid pregame choice escaped validation");
        BrainSetting("_fullControlEnabled", false);
        Require(TurnOrderPacket(pregame, out StateProbeExecutor disabledRules) == 0 && disabledRules.TurnOrderScriptCalls == 1, "Disabled full control changed turn-order script");
        BrainSetting("_fullControlEnabled", true); BrainSetting("_timeoutMs", 5000);
        BrainSetting("_consecutiveTimeouts", 0);
        GameAI startAI = ProbeAI(pregame, out StateProbeExecutor startRules);
        pregame.IsFirst = true; startAI.OnStart();
        using (JsonDocument confirmed = JsonDocument.Parse(BrainState.Capture(pregame)))
            Require(confirmed.RootElement.GetProperty("first_player").GetInt32() == 0, "Server first order missing");
        pregame.IsFirst = false; startAI.OnStart();
        using (JsonDocument confirmed = JsonDocument.Parse(BrainState.Capture(pregame)))
            Require(confirmed.RootElement.GetProperty("first_player").GetInt32() == 1, "Server second order missing or previous game leaked");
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
        // Same board, different incoming monsters. Neither target is in a visible zone,
        // so only the SELECT_POSITION packet identifies which card needs a stance.
        Require(PositionPacket(duel, 1001, 5) == 1, "Incoming attack-position monster identity was lost");
        Require(PositionPacket(duel, 1002, 5) == 4, "Incoming defense-position monster identity was lost");
        Require(PositionPacket(duel, 0, 5) == 4, "Unknown position target was not kept distinct");
        Require(PositionPacket(duel, 1001, 4) == 4, "Single legal position should bypass the model");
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
        duel.CurrentChain.Clear(); duel.CurrentChainInfo.Clear(); duel.SolvingChainIndex = 0;
        duel.LastChainPlayer = -1; duel.Player = 1; duel.Phase = DuelPhase.Draw;
        ClientCard activation = Make(1001, 0, CardLocation.MonsterZone, 1);
        duel.Fields[0].MonsterZone[1] = activation;
        GameAI ai = ProbeAI(duel, out StateProbeExecutor rules);
        Require(ai.OnSelectChain(new List<ClientCard> { activation }, new List<int> { 1001 << 4 }, new List<bool> { false }) == -1 && rules.ScriptCalls == 0, "Explicit full-control pass reached script activation");
        Require(ai.OnSelectChain(new List<ClientCard> { activation, activation }, new List<int> { 1001 << 4, (1001 << 4) + 1 }, new List<bool> { false, false }) == 1 && rules.ScriptCalls == 0, "Full-control same-card effect choice lost its index");
        Require(ai.OnSelectChain(new List<ClientCard> { first, activation }, new List<int> { -1, (1001 << 4) + 1 }, new List<bool> { false, true }) == 1 && rules.ScriptCalls == 0, "Mandatory effect was skipped");
        BrainSetting("_fullControlEnabled", false);
        Require(ai.OnSelectChain(new List<ClientCard> { activation }, new List<int> { 1001 << 4 }, new List<bool> { false }) == 0 && rules.ScriptCalls == 1, "Disabled full control changed script behavior");
        BrainSetting("_fullControlEnabled", true);
        BrainSetting("_timeoutMs", 200);
        Require(ai.OnSelectChain(new List<ClientCard> { activation }, new List<int> { 1001 << 4 }, new List<bool> { false }) == 0 && rules.ScriptCalls == 2, "Model failure did not fall back to script");
        BrainSetting("_timeoutMs", 5000);
        duel.Player = 0; duel.Phase = DuelPhase.Main1;
        BrainSetting("_current", null); // First idle command must not require prior script activation.
        MainPhase many = new MainPhase { CanBattlePhase = true, CanEndPhase = true };
        for (int i = 0; i < 12; ++i)
        {
            ClientCard card = Make(1001 + i, 0, CardLocation.Hand, i, 8);
            card.ActionIndex[(int)MainPhaseAction.MainAction.Summon] = 100 + i;
            many.SummonableCards.Add(card);
        }
        MainPhaseAction afterTen = ai.OnSelectIdleCmd(many);
        Require(afterTen.Action == MainPhaseAction.MainAction.Summon && afterTen.Index == 111, "Main-phase action after ten was dropped");
        MainPhase repos = new MainPhase { CanEndPhase = true };
        activation.ActionIndex[(int)MainPhaseAction.MainAction.Repos] = 37; repos.ReposableCards.Add(activation);
        MainPhaseAction changed = ai.OnSelectIdleCmd(repos);
        Require(changed.Action == MainPhaseAction.MainAction.Repos && changed.Index == 37, "Reposition action missing or wrong index");
        MainPhase effects = new MainPhase { CanEndPhase = true };
        foreach (int desc in new int[] { 1001 << 4, (1001 << 4) + 1 })
        {
            effects.ActivableCards.Add(activation); effects.ActivableDescs.Add(desc);
            activation.ActionActivateIndex[desc] = desc == (1001 << 4) ? 7 : 9;
        }
        MainPhaseAction effectPick = ai.OnSelectIdleCmd(effects);
        Require(effectPick.Action == MainPhaseAction.MainAction.Activate && effectPick.Index == 9, "Same-card idle effect mapping incorrect");
        // A self-owned chain must not be rejected just because the opponent did not act.
        duel.LastChainPlayer = 0;
        duel.CurrentChain.Add(activation);
        duel.CurrentChainInfo.Add(new ChainInfo(activation, 0, 1001 << 4));
        Require(ai.OnSelectChain(new List<ClientCard> { first, activation }, new List<int> { -1, (1001 << 4) + 1 }, new List<bool> { false, false }) == 1, "Own-chain continuation was not delegated");
        Require(ai.OnSelectChain(new List<ClientCard> { activation }, new List<int> { (1001 << 4) + 1 }, new List<bool> { false }) == -1 && rules.ScriptCalls == 2, "Own-chain pass was overridden");
        int[][] sortEntries = new int[][] { new int[] { 102, 4, 0 }, new int[] { 104, 16, 0 }, new int[] { 107, 2, 1 } };
        Require(SortChainPacket(duel, sortEntries).SequenceEqual(new byte[] { 2, 0, 1 }), "Sort-chain three-cycle was ignored or encoded backwards");
        int[][] sameName = new int[][] { new int[] { 102, 4, 0 }, new int[] { 102, 4, 3 } };
        Require(SortChainPacket(duel, sameName).SequenceEqual(new byte[] { 1, 0 }), "Duplicate sort-chain entries lost identity");
        int[][] unknown = new int[][] { new int[] { 0, 16, 9 }, new int[] { 107, 2, 1 } };
        Require(SortChainPacket(duel, unknown).SequenceEqual(new byte[] { 1, 0 }), "Unknown sort-chain entry was dropped");
        BrainSetting("_fullControlEnabled", false);
        Require(SortChainPacket(duel, sortEntries).SequenceEqual(new byte[] { 255, 255, 255, 255 }), "Disabled mode changed sort-chain fallback");
        BrainSetting("_fullControlEnabled", true);
        BrainSetting("_timeoutMs", 200);
        Require(SortChainPacket(duel, sortEntries).SequenceEqual(new byte[] { 255, 255, 255, 255 }), "Sort-chain timeout did not preserve default order");
        BrainSetting("_timeoutMs", 5000);
        // Actual packet path, duplicate IDs, both seats and legal self-target.
        ActivationLifecycle(duel);
        DrollLifecycle();
        EffectLedgerLifecycle(args[0] + ".turn-effects.json");
        IdentityLifecycle();
        duel.Turn++; duel.Player=0; duel.Phase=DuelPhase.Main1;
        duel.IsFirst=true;
        BrainSetting("_timeoutMs",5000); BrainSetting("_consecutiveTimeouts",0);
        Require(SelectionPacket(duel).SequenceEqual(new byte[] {1,1}),"Model enemy choice changed on wire");
        Require(SelectionPacket(duel).SequenceEqual(new byte[] {1,0}),"Legal self-target was overridden");
        duel.IsFirst=false;
        Require(SelectionPacket(duel).SequenceEqual(new byte[] {1,2}),"Duplicate identity or seat mapping changed");
        BrainSetting("_timeoutMs",300);
        Require(SelectionPacket(duel).SequenceEqual(new byte[] {1,2}),"Invalid answer did not retain script fallback");
        BrainSetting("_spentMs",999999);
        Require(SelectionPacket(duel).SequenceEqual(new byte[] {1,2}),"Budget fallback changed script output");
        BrainSetting("_spentMs",0);
        // Unwritable audit must never alter the actual game response.
        DecisionTrace.Configure(args[0]+"/missing/audit");
        BrainSetting("_spentMs",999999);
        Require(SelectionPacket(duel).SequenceEqual(new byte[] {1,2}),"Audit I/O failure affected a duel");
        string hash = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(loaded))).ToLowerInvariant();
        Console.WriteLine("STATE_CONTRACT_RESULT=" + JsonSerializer.Serialize(new { success = true, windbot_sha256 = hash, questions = 45, attribute_race_query_lifecycle = true, identity_query_values = true, identity_unknown_not_static = true, identity_move_reset = true, identity_hidden_redaction = true, identity_composite_masks = true, identity_position_reset = true, droll_resolved_turn_facts_lifecycle = true, droll_negated_and_disabled = true, droll_survives_event_truncation = true, activation_source_protocol_lifecycle = true, activation_source_questions = 7, activation_reset_on_start_turn_phase = true, activation_invalid_link_unknown = true, position_target_identity = true, position_wire_responses = new int[] { 1, 4, 4 }, single_position_bypasses_model = true, decision_trace = true, selection_wire_verified = true, budget_fallback_receipt = true, turn_order_wire = new int[] { 1, 0 }, pregame_no_fabricated_board = true, turn_order_failure_fallback = true, server_confirmed_order = true, chain_order_wire = new int[] { 2, 0, 1 }, duplicate_chain_entries = true, unknown_chain_entry = true, own_chain_continuation = true, chain_sort_timeout_fallback = true, full_chain_control = true, explicit_pass_stops_script = true, disabled_mode_preserved = true, injected_model_failure_fallback = true, complete_idle_actions = true, repos_index = 37, effect_menu_text = true, option_wire_responses = new int[] { 0, 1, 2 }, effect_wire_responses = new int[] { 1, 0, 1 }, selection_context = true, large_candidate_count = 25, selection_context_reset = true, snapshot_version = 1, synthetic_card_cache = true, redaction = true, dynamic_queries = true, counters = true, history_bounded = true, history_isolated = true, history_reset = true, no_retroactive_reveal = true, lp_delta = true }));
        return 0;
    }
}
