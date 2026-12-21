package dev.maplesu.manager.runtime;

final class NativeSu {
    static native android.os.Bundle run(long token, String[] argv, int timeoutMs);
    static native long startStreaming(long token, String[] argv, int input, int output, int error, boolean globalMount);
    static native int killStreaming(long pid, int signal);
    static native int reapStreaming(long pid, int timeoutMs);
}
