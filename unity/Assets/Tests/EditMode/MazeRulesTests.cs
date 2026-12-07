using System;
using System.Linq;
using MazeSolver;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using NUnit.Framework;
using UnityEngine;

public sealed class MazeRulesTests
{
    [Test]
    public void FixedMapAndObservationHaveCorrectOrientation()
    {
        var board = new MazeBoard();
        Assert.AreEqual(new Vector2Int(1, 1), board.Position);
        Assert.AreEqual("wall", MazeBoard.Tile(new Vector2Int(2, 1)));
        Assert.AreEqual("floor", MazeBoard.Tile(new Vector2Int(1, 2)));
        Assert.AreEqual("goal", MazeBoard.Tile(MazeBoard.Goal));
        var request = MazeProtocol.Observation("test", 0, board, null);
        Assert.AreEqual(JTokenType.Null, request["previous_outcome"].Type);
        Assert.AreEqual(4, ((JArray)request["nearby"]).Count);
        Assert.AreEqual(8, request.Properties().Count());
        Assert.AreEqual(15, (int)request["maze_size"]);
        Assert.IsNull(request["map"]);
    }

    [Test]
    public void LegalMoveWallRejectionAndReset()
    {
        var board = new MazeBoard();
        Assert.AreEqual("blocked", (string)board.Apply(new Vector2Int(2, 1))["status"]);
        Assert.AreEqual(MazeBoard.Start, board.Position);
        var result = board.Apply(new Vector2Int(1, 2));
        Assert.IsTrue((bool)result["success"]);
        Assert.AreEqual(JTokenType.Null, result["reason"].Type);
        Assert.AreEqual(new Vector2Int(1, 2), board.Position);
        board.Reset();
        Assert.AreEqual(MazeBoard.Start, board.Position);
    }

    [TestCase(2, 2, "not_adjacent")]
    [TestCase(1, 1, "not_adjacent")]
    [TestCase(1, 4, "not_adjacent")]
    [TestCase(-1, 1, "out_of_bounds")]
    [TestCase(15, 1, "out_of_bounds")]
    [TestCase(int.MinValue, 1, "out_of_bounds")]
    public void IllegalDestinationDoesNotMove(int x, int y, string reason)
    {
        var board = new MazeBoard();
        var result = board.Apply(new Vector2Int(x, y));
        Assert.AreEqual("invalid_move", (string)result["status"]);
        Assert.AreEqual(reason, (string)result["reason"]);
        Assert.AreEqual(MazeBoard.Start, board.Position);
    }

    [Test]
    public void MapHasReachableGoalAndGoalOutcomeIsAccurate()
    {
        // Explicit test inputs verify this fixed map; production never uses a
        // route or automated move selector. Only the LLM supplies game moves.
        var board = new MazeBoard();
        var inputs = new[] {
            new Vector2Int(1,2), new Vector2Int(2,2), new Vector2Int(3,2), new Vector2Int(3,1),
            new Vector2Int(4,1), new Vector2Int(5,1), new Vector2Int(5,2),
            new Vector2Int(11,10), new Vector2Int(12,10), new Vector2Int(13,10),
            new Vector2Int(13,11), new Vector2Int(13,12), MazeBoard.Goal
        };
        JObject outcome = null;
        foreach (var p in inputs)
        {
            outcome = board.Apply(p);
            Assert.IsTrue((bool)outcome["success"], "Move to " + p);
        }
        Assert.IsTrue(board.AtGoal);
        Assert.AreEqual("goal_reached", (string)outcome["status"]);
    }

    [Test]
    public void PitAndFireReportDifferentActualOutcomes()
    {
        var board = new MazeBoard();
        board.Apply(new Vector2Int(1, 2));
        board.Apply(new Vector2Int(2, 2));
        var pit = board.Apply(new Vector2Int(2, 3));
        Assert.AreEqual("blocked", (string)pit["status"]);
        Assert.AreEqual("pit", (string)pit["reason"]);
        Assert.IsFalse((bool)pit["success"]);
        Assert.AreEqual(new Vector2Int(2, 2), board.Position);
        board.Apply(new Vector2Int(3, 2));
        var fire = board.Apply(new Vector2Int(4, 2));
        Assert.AreEqual("fire_reset", (string)fire["status"]);
        Assert.IsTrue((bool)fire["success"]);
        Assert.IsTrue(JToken.DeepEquals(MazeBoard.Point(MazeBoard.Start), fire["position"]));
    }

    [Test]
    public void TeleportTriggersOnlyOnEntryAndWorksInBothDirections()
    {
        var board = new MazeBoard();
        foreach (var point in new[] { new Vector2Int(1,2), new Vector2Int(2,2), new Vector2Int(3,2),
            new Vector2Int(3,1), new Vector2Int(4,1), new Vector2Int(5,1) })
            Assert.IsTrue((bool)board.Apply(point)["success"]);
        var entry = new Vector2Int(5, 2);
        var landing = new Vector2Int(10, 10);
        Assert.IsTrue(board.Observe().Any(tile => (string)tile["tile"] == "teleport" && tile["destination"] == null));
        var outcome = board.Apply(entry);
        Assert.AreEqual("teleported", (string)outcome["status"]);
        Assert.IsTrue(JToken.DeepEquals(MazeBoard.Point(landing), outcome["position"]));
        Assert.AreEqual(landing, board.Position);
        Assert.AreEqual("moved", (string)board.Apply(new Vector2Int(11, 10))["status"]);
        Assert.AreEqual("teleported", (string)board.Apply(landing)["status"]);
        Assert.AreEqual(entry, board.Position);
    }

    [Test]
    public void SecondTeleportPairWorksIndependentlyInBothDirections()
    {
        var board = new MazeBoard();
        foreach (var point in new[] { new Vector2Int(1,2), new Vector2Int(2,2), new Vector2Int(3,2),
            new Vector2Int(3,1), new Vector2Int(4,1), new Vector2Int(5,1), new Vector2Int(5,2),
            new Vector2Int(9,10) })
            Assert.IsTrue((bool)board.Apply(point)["success"]);

        var first = new Vector2Int(7, 11);
        var second = new Vector2Int(8, 10);
        Assert.AreEqual("A", MazeBoard.TeleportLabel(new Vector2Int(10, 10)));
        Assert.AreEqual("B", MazeBoard.TeleportLabel(first));
        Assert.AreEqual("B", MazeBoard.TeleportLabel(second));
        Assert.AreEqual("teleport", (string)board.Observe().Single(tile =>
            (int)tile["x"] == second.x && (int)tile["y"] == second.y)["tile"]);
        var outcome = board.Apply(second);
        Assert.AreEqual("teleported", (string)outcome["status"]);
        Assert.IsTrue(JToken.DeepEquals(MazeBoard.Point(first), outcome["position"]));
        Assert.AreEqual(first, board.Position);
        Assert.AreEqual("moved", (string)board.Apply(new Vector2Int(6, 11))["status"]);
        Assert.AreEqual("teleported", (string)board.Apply(first)["status"]);
        Assert.AreEqual(second, board.Position);
    }

    [Test]
    public void ResponseIdentityAndAcknowledgementAreChecked()
    {
        Assert.AreEqual(new Vector2Int(1, 2), MazeProtocol.Decision(
            "{\"session_id\":\"s\",\"turn\":0,\"move\":{\"action\":\"move\",\"x\":1,\"y\":2}}", "s", 0));
        Assert.Throws<FormatException>(() => MazeProtocol.Decision(
            "{\"session_id\":\"old\",\"turn\":0,\"move\":{\"action\":\"move\",\"x\":1,\"y\":2}}", "s", 0));
        MazeProtocol.Acknowledgement("{\"session_id\":\"s\",\"turn\":0,\"recorded\":true}", "s", 0);
        Assert.Throws<FormatException>(() => MazeProtocol.Acknowledgement(
            "{\"session_id\":\"s\",\"turn\":0,\"recorded\":false}", "s", 0));
    }

    [TestCase("{}")]
    [TestCase("{\"action\":\"move\",\"x\":\"1\",\"y\":2}")]
    [TestCase("{\"action\":\"move\",\"x\":true,\"y\":2}")]
    [TestCase("{\"action\":\"move\",\"x\":1.5,\"y\":2}")]
    [TestCase("{\"action\":\"jump\",\"x\":1,\"y\":2}")]
    [TestCase("{\"action\":\"move\",\"x\":1,\"y\":2,\"extra\":0}")]
    public void MalformedMoveIsAnError(string move)
    {
        Assert.Throws<FormatException>(() => MazeProtocol.Decision(
            "{\"session_id\":\"s\",\"turn\":0,\"move\":" + move + "}", "s", 0));
    }

    [Test]
    public void DuplicateAndBrokenJsonAreRejected()
    {
        Assert.Throws<JsonReaderException>(() => MazeProtocol.ParseObject("{\"x\":1,\"x\":2}"));
        Assert.Throws<JsonReaderException>(() => MazeProtocol.ParseObject("not json"));
    }
}
