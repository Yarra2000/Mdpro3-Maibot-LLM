using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using WindBot;
using WindBot.Game;
using WindBot.Game.AI;
using YGOSharp.OCGWrapper;
using YGOSharp.OCGWrapper.Enums;

// 仅构造客户端可见状态并调用现有 DLL 的问答方法，不连接游戏服务器。
internal sealed class ProbeExecutor : Executor
{
    internal ProbeExecutor(Duel duel) : base(null, duel) { }
}

internal static class Program
{
    private static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        Config.Load(new string[]
        {
            "BrainFile=" + args[0], "BrainFullControl=true", "BrainIdleChoice=true",
            "BrainTimeoutMs=5000", "BrainBudgetMs=20000", "BrainVerbose=false"
        });
        NamedCardsManager.Init(args[1]);
        Duel duel = new Duel();
        duel.Fields[0].Init(40, 15, 0);
        duel.Fields[1].Init(40, 15, 1);
        duel.Fields[0].LifePoints = duel.Fields[1].LifePoints = 8000;
        duel.Turn = 2;
        duel.Player = 0;
        duel.Phase = DuelPhase.Main1;
        ClientCard chamber = new ClientCard(32600024, CardLocation.Hand, 0);
        ClientCard lorpar = new ClientCard(15848542, CardLocation.Hand, 1);
        duel.Fields[0].Hand.Add(chamber);
        duel.Fields[0].Hand.Add(lorpar);
        MaiBotBrain.NoteCurrent(new ProbeExecutor(duel), null);

        int idle = MaiBotBrain.AskIdleChoice(new List<string> { "召唤 半龙女仆·寝室龙女", "结束回合" }, true);
        IList<ClientCard> selected = MaiBotBrain.AskCardSelection(new List<ClientCard> { chamber, lorpar }, 2, 2, 0, false, false, duel);
        int yesno = MaiBotBrain.AskSimpleChoice("select_yesno", new List<string> { "发动", "不发动" }, duel);
        int[] codes = selected == null ? new int[0] : selected.Select(card => card.Id).ToArray();
        string dll = typeof(MaiBotBrain).Assembly.Location;
        string hash = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(dll))).ToLowerInvariant();
        bool success = idle == 1 && yesno == 1 && codes.SequenceEqual(new int[] { 32600024, 15848542 });
        Console.WriteLine("CONTRACT_RESULT=" + JsonSerializer.Serialize(new { success, idle, yesno, selected_codes = codes, windbot_sha256 = hash }));
        return success ? 0 : 1;
    }
}
