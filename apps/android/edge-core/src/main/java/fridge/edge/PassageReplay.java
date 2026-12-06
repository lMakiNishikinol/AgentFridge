package fridge.edge;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;

/** Desktop entry point for already associated zone observations. */
public final class PassageReplay {
    public static void main(String[] args) throws Exception {
        if (args.length != 1) throw new IllegalArgumentException("Usage: PassageReplay <max-gap-ns>");
        var tracker = new PassageTracker(Long.parseLong(args[0]));
        try (var input = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
            String line;
            int index = 0;
            while ((line = input.readLine()) != null) {
                index++;
                String[] fields = line.split(",", -1);
                if (fields.length != 4 || !fields[2].matches("[A-Za-z0-9_-]{1,120}")) {
                    throw new IllegalArgumentException("Invalid observation at line " + index);
                }
                var passage = tracker.observe(fields[2], PassageTracker.Zone.valueOf(fields[3]),
                        Long.parseLong(fields[0]), Long.parseLong(fields[1]));
                if (passage != null) {
                    System.out.printf("%s,%s,%d,%d%n", passage.track(), passage.direction(),
                            passage.startFrame(), passage.endFrame());
                }
            }
        }
    }
}
