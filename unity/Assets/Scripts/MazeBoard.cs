using System;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace MazeSolver
{
    // Map data and movement only. This class never chooses a move.
    public sealed class MazeBoard
    {
        public const int Size = 15;
        public static readonly Vector2Int Start = new Vector2Int(1, 1);
        public static readonly Vector2Int Goal = new Vector2Int(13, 13);
        private static readonly (string Label, Vector2Int First, Vector2Int Second)[] TeleportPairs = {
            ("A", new Vector2Int(5, 2), new Vector2Int(10, 10)),
            ("B", new Vector2Int(7, 11), new Vector2Int(8, 10))
        };

        // Rows run from top (y=14) to bottom (y=0).
        private static readonly string[] Rows = {
            "###############",
            "#.......#....G#",
            "#.#####.#.###.#",
            "#...#...#...#.#",
            "###.#.##......#",
            "#######..####.#",
            "#...#....#....#",
            "#.#.#.##.#.##.#",
            "#.#...#..#..#.#",
            "#.###.#.###.#.#",
            "#...#....#..#.#",
            "##P.####.#.##.#",
            "#...F.........#",
            "#S#...##.###..#",
            "###############"
        };

        public Vector2Int Position { get; private set; } = Start;
        public bool AtGoal => Position == Goal;

        public static bool InBounds(Vector2Int p) => p.x >= 0 && p.x < Size && p.y >= 0 && p.y < Size;
        public static bool IsAdjacent(Vector2Int a, Vector2Int b) => Math.Abs((long)a.x - b.x) + Math.Abs((long)a.y - b.y) == 1;

        private static (string Label, Vector2Int Destination)? FindTeleport(Vector2Int position)
        {
            foreach (var pair in TeleportPairs)
            {
                if (position == pair.First) return (pair.Label, pair.Second);
                if (position == pair.Second) return (pair.Label, pair.First);
            }
            return null;
        }

        public static string TeleportLabel(Vector2Int position) => FindTeleport(position)?.Label;

        public static string Tile(Vector2Int p)
        {
            if (!InBounds(p)) return "out_of_bounds";
            if (FindTeleport(p).HasValue) return "teleport";
            return Rows[Size - 1 - p.y][p.x] switch
            {
                '#' => "wall",
                'P' => "pit",
                'F' => "fire",
                'G' => "goal",
                _ => "floor"
            };
        }

        public void Reset() => Position = Start;

        public JArray Observe()
        {
            var result = new JArray();
            foreach (var offset in new[] { Vector2Int.up, Vector2Int.right, Vector2Int.down, Vector2Int.left })
            {
                var p = Position + offset;
                result.Add(new JObject { ["x"] = p.x, ["y"] = p.y, ["tile"] = Tile(p) });
            }
            return result;
        }

        public JObject Apply(Vector2Int destination)
        {
            string reason = null;
            string status;
            bool success = false;
            string tile = Tile(destination);
            if (!InBounds(destination)) { status = "invalid_move"; reason = "out_of_bounds"; }
            else if (!IsAdjacent(Position, destination)) { status = "invalid_move"; reason = "not_adjacent"; }
            else if (tile == "wall" || tile == "pit") { status = "blocked"; reason = tile; }
            else
            {
                success = true;
                switch (tile)
                {
                    case "fire":
                        Position = Start;
                        status = "fire_reset";
                        reason = "fire";
                        break;
                    case "teleport":
                        Position = FindTeleport(destination).Value.Destination;
                        status = "teleported";
                        reason = "teleport";
                        break;
                    default:
                        Position = destination;
                        status = AtGoal ? "goal_reached" : "moved";
                        break;
                }
            }
            return new JObject {
                ["success"] = success, ["status"] = status,
                ["position"] = Point(Position),
                ["reason"] = reason == null ? JValue.CreateNull() : new JValue(reason)
            };
        }

        public static JObject Point(Vector2Int p) => new JObject { ["x"] = p.x, ["y"] = p.y };
    }
}
