"""Replay recorded door-zone observations through the Android event core."""

import argparse
import csv
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys


def replay(trace, java, classes, max_gap_ns):
    command = [str(java), "-cp", str(classes), "fridge.edge.PassageReplay", str(max_gap_ns)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        # The replay interpreter emits one short line per crossing. Reading concurrently
        # prevents pipe backpressure on clips with many crossings.
        from threading import Thread

        passages = []
        reader = Thread(target=lambda: passages.extend(csv.reader(process.stdout)))
        reader.start()
        try:
            writer = csv.writer(process.stdin, lineterminator="\n")
            for line in trace:
                frame = json.loads(line, parse_float=Decimal)
                time_ns = int(frame["media_time_s"] * 1_000_000_000)
                for observation in frame["zones"] or ():
                    writer.writerow((frame["frame"], time_ns, observation["track_id"],
                                     observation["zone"].upper()))
        finally:
            process.stdin.close()
            reader.join()
        if process.wait():
            raise ValueError("共享事件核心拒绝了回放输入")
    return [{"track_id": track, "direction": direction.lower(), "start_frame": int(start),
             "end_frame": int(end)} for track, direction, start, end in passages]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--java", required=True, type=Path)
    parser.add_argument("--classes", required=True, type=Path)
    parser.add_argument("--max-gap-ns", type=int, default=250_000_000)
    args = parser.parse_args()
    if args.max_gap_ns < 1:
        parser.error("--max-gap-ns must be positive")
    try:
        with args.trace.open(encoding="utf-8") as trace:
            result = replay(trace, args.java, args.classes, args.max_gap_ns)
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(2, f"回放失败：{error}\n")
    json.dump({"source": "shared_event_core", "crossings": result}, sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == "__main__":
    main()
