package dev.maplesu.manager.runtime;

import android.os.Bundle;
import java.util.ArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

public final class CleanupTest {
    static native void configure(int mode);
    static native int stat(int what);
    static native void release();
    private static void check(boolean value, String message) { if (!value) throw new AssertionError(message); }
    private static Bundle run() { return NativeSu.run(1, new String[]{"/bin/true"}, 1); }
    private static long start() { return NativeSu.startStreaming(1, new String[]{"/bin/true"}, -1, -1, -1, false); }
    private static int control() { return NativeSuControl.apply(1, 1, new byte[88]); }

    private static void limits() {
        int initialForks = stat(0);
        check(run().getInt("code") == 124, "one-shot timeout changed");
        check(control() == -110, "control timeout changed");
        for (int i = 0; i < 2; ++i) { long pid = start(); check(pid > 0, "initial stream rejected"); NativeSu.killStreaming(pid, 9); }
        check(stat(0) == initialForks + 4, "unexpected pre-cap fork count");
        check(run().getInt("code") == 127, "one-shot budget bypassed");
        check(control() == -11, "control budget bypassed");
        check(start() == -4 && stat(0) == initialForks + 4, "stream budget bypassed");
        release();
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(3);
        int result;
        do { result = control(); Thread.yield(); } while (result == -11 && System.nanoTime() < deadline);
        check(result == 0 && stat(0) == initialForks + 5, "completed cleanup did not restore exactly one call");
    }

    public static void main(String[] args) throws Exception {
        System.load(args[0]);
        String scenario = args[1];
        switch (scenario) {
            case "normal" -> {
                configure(0);
                Bundle result = NativeSu.run(1, new String[]{"/bin/sh", "-c", "printf 'ordered-output'; printf 'original-error' >&2"}, 3000);
                check(result.getInt("code") == 0, "real fork/exec failed");
                check(result.getString("out").equals("ordered-output") && result.getString("err").equals("original-error"), "real output changed");
                check(control() == 0, "control child failed");
                check(NativeSu.run(0, new String[]{"/bin/true"}, 3000).getInt("code") == 126, "zero token accepted");
            }
            case "echild" -> {
                configure(2);
                check(run().getInt("code") == -1, "wait failure became success/timeout");
                check(stat(1) == 0, "ECHILD pid was signalled");
                for (int i = 0; i < 8; ++i) check(control() == -1, "ECHILD reservation leaked");
            }
            case "wait-error" -> {
                configure(3);
                for (int i = 0; i < 4; ++i) check(run().getInt("code") == -1, "original wait failure changed");
                check(stat(1) == 0, "unknown wait failure signalled pid");
                check(start() == -4 && control() == -11 && stat(0) == 4, "wait error lost cleanup ownership");
                release();
                check(control() == 0 && stat(0) == 5, "wait error fallback was not collected");
            }
            case "concurrent-admission" -> {
                configure(1);
                var pool = Executors.newFixedThreadPool(20);
                var ready = new CountDownLatch(20);
                var go = new CountDownLatch(1);
                var futures = new ArrayList<Future<Long>>();
                try {
                    for (int i = 0; i < 20; ++i) futures.add(pool.submit(() -> { ready.countDown(); go.await(); return start(); }));
                    check(ready.await(3, TimeUnit.SECONDS), "workers not ready"); go.countDown();
                    var pids = new ArrayList<Long>();
                    for (var future : futures) { long pid = future.get(3, TimeUnit.SECONDS); if (pid > 0) pids.add(pid); else check(pid == -4, "wrong rejection"); }
                    check(pids.size() == 4 && stat(0) == 4, "concurrent calls oversubscribed budget");
                    for (long pid : pids) NativeSu.killStreaming(pid, 9);
                    release(); check(control() == 0, "concurrent reservations did not recover");
                } finally { go.countDown(); pool.shutdownNow(); }
            }
            case "fork-failure", "pipe-failure" -> {
                configure(scenario.equals("fork-failure") ? 6 : 7);
                for (int i = 0; i < 8; ++i) check(start() == -3, "pre-fork failure leaked reservation");
                configure(1); limits();
            }
            default -> {
                configure(switch (scenario) { case "attr-failure" -> 4; case "detach-failure" -> 5; case "threaded" -> 8; case "kill-failure" -> 9; default -> 1; });
                limits();
            }
        }
        System.out.println("PASS " + scenario + " forks=" + stat(0) + " signals=" + stat(1));
    }
}
