package dev.maplesu.manager.jailbreak;

import android.net.LocalServerSocket;
import android.system.Os;
import java.io.IOException;
import java.lang.reflect.Constructor;
import java.net.SocketTimeoutException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/** Actual product wait loop; Android socket and poll calls stop at the explicit fixture. */
public final class PendingLeaseSourceHostTest {
    private static int checks;

    private static void check(boolean value, String message) {
        checks++;
        if (!value) throw new AssertionError(message);
    }

    private static RootShellLease.PendingLease pending(LocalServerSocket server) throws Exception {
        Constructor<RootShellLease.PendingLease> constructor = RootShellLease.PendingLease.class
            .getDeclaredConstructor(LeaseProtocol.Provider.class, int.class, String.class, byte[].class,
                String.class, LocalServerSocket.class);
        constructor.setAccessible(true);
        return constructor.newInstance(LeaseProtocol.Provider.GHOSTLOCK, 10001,
            "00000000-0000-0000-0000-000000000001", new byte[32], "fixture", server);
    }

    private static IOException failure(Checked action) throws Exception {
        try { action.run(); }
        catch (IOException error) { return error; }
        throw new AssertionError("wait unexpectedly succeeded");
    }

    private interface Checked { void run() throws Exception; }

    public static void main(String[] args) throws Exception {
        LocalServerSocket server = new LocalServerSocket("source-exit");
        RootShellLease.PendingLease pending = pending(server);
        int before = Os.polls;
        long started = System.nanoTime();
        IOException exit = failure(() -> pending.await(300, TimeUnit.SECONDS,
            () -> "GHOSTLOCK_PROVIDER_EXIT_BEFORE_HANDOVER:64"));
        check(exit.getMessage().equals("GHOSTLOCK_PROVIDER_EXIT_BEFORE_HANDOVER:64"), "source exit lost");
        check(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started) < 2000, "wait used the 300s deadline");
        check(Os.polls == before && server.accepts == 0, "failed source reached poll/accept");
        check(server.closed, "failed source left its listener open");
        boolean reused = false;
        try { pending.await(1, TimeUnit.SECONDS, () -> null); }
        catch (IllegalStateException error) { reused = error.getMessage().equals("LEASE_AWAIT_ALREADY_USED"); }
        check(reused, "a completed source wait replayed its lease");

        LocalServerSocket laterServer = new LocalServerSocket("later-source-exit");
        RootShellLease.PendingLease later = pending(laterServer);
        AtomicBoolean sourceExited = new AtomicBoolean();
        Os.afterPoll = () -> sourceExited.set(true);
        before = Os.polls;
        IOException laterExit;
        try {
            laterExit = failure(() -> later.await(300, TimeUnit.SECONDS,
                () -> sourceExited.get() ? "GHOSTLOCK_PROVIDER_EXIT_BEFORE_HANDOVER:73" : null));
        } finally { Os.afterPoll = null; }
        check(laterExit.getMessage().endsWith(":73"), "later source exit lost");
        check(Os.polls == before + 1, "wait did not re-observe source after its original poll");
        check(laterServer.closed, "later failed source leaked its listener");

        LocalServerSocket interruptedServer = new LocalServerSocket("interrupted");
        RootShellLease.PendingLease interrupted = pending(interruptedServer);
        Thread.currentThread().interrupt();
        try {
            IOException error = failure(() -> interrupted.await(300, TimeUnit.SECONDS,
                () -> { throw new AssertionError("cancelled wait inspected its source"); }));
            check(error.getMessage().equals("JAILBREAK_CANCELLED"), "interrupt lost");
            check(Thread.currentThread().isInterrupted(), "interrupt flag cleared");
        } finally { Thread.interrupted(); }
        check(interruptedServer.closed, "interrupted listener leaked");

        LocalServerSocket closedServer = new LocalServerSocket("closed");
        RootShellLease.PendingLease closed = pending(closedServer);
        closed.close();
        IOException closedError = failure(() -> closed.await(300, TimeUnit.SECONDS,
            () -> { throw new AssertionError("closed wait inspected its source"); }));
        check(closedError.getMessage().equals("LEASE_PENDING_CLOSED"), "explicit close lost");

        LocalServerSocket deadlineServer = new LocalServerSocket("deadline");
        RootShellLease.PendingLease deadline = pending(deadlineServer);
        IOException timeout = failure(() -> deadline.await(20, TimeUnit.MILLISECONDS, () -> null));
        check(timeout instanceof SocketTimeoutException && timeout.getMessage().equals("LEASE_TIMEOUT"),
            "a live source changed the original deadline");
        check(deadlineServer.closed && deadlineServer.accepts == 0, "deadline listener leaked or accepted");
        System.out.println("PendingLeaseSourceHostTest: " + checks + " assertions passed");
    }
}
