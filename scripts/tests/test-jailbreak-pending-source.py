"""Drive real PendingLease.await with an explicit Android socket/poll boundary fixture."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import native_toolchain

STUBS = {
    "android/net/Credentials.java": """package android.net;
public class Credentials { public int getPid(){return 1;} public int getUid(){return 0;} }
""",
    "android/net/LocalServerSocket.java": """package android.net;
import java.io.*;
public class LocalServerSocket implements Closeable {
 public boolean closed; public int accepts;
 public LocalServerSocket(String name) throws IOException {}
 public FileDescriptor getFileDescriptor(){return new FileDescriptor();}
 public LocalSocket accept() throws IOException { accepts++; throw new IOException("UNEXPECTED_ACCEPT"); }
 public void close() throws IOException {closed=true;}
}
""",
    "android/net/LocalSocket.java": """package android.net;
import java.io.*;
public class LocalSocket implements Closeable {
 public Credentials getPeerCredentials() throws IOException {throw new IOException("UNEXPECTED_PEER");}
 public InputStream getInputStream() throws IOException {throw new IOException("UNEXPECTED_INPUT");}
 public OutputStream getOutputStream() throws IOException {throw new IOException("UNEXPECTED_OUTPUT");}
 public void setFileDescriptorsForSend(FileDescriptor[] files){}
 public void shutdownOutput() throws IOException {} public void shutdownInput() throws IOException {}
 public void close() throws IOException {}
}
""",
    "android/os/Process.java": """package android.os;
public class Process {public static int myUid(){return 10001;}}
""",
    "android/system/ErrnoException.java": """package android.system;
public class ErrnoException extends Exception {public final int errno=0;}
""",
    "android/system/OsConstants.java": """package android.system;
public class OsConstants {public static final int POLLIN=1,EINTR=4,F_SETFD=2,FD_CLOEXEC=1;}
""",
    "android/system/StructPollfd.java": """package android.system;
import java.io.FileDescriptor;
public class StructPollfd {public FileDescriptor fd; public short events,revents;}
""",
    "android/system/Os.java": """package android.system;
import java.io.FileDescriptor;
public class Os {
 public static int polls; public static Runnable afterPoll;
 public static int poll(StructPollfd[] fds,int timeout) throws ErrnoException {
  polls++; if(afterPoll!=null)afterPoll.run();
  try{Thread.sleep(Math.min(timeout,5));}catch(InterruptedException e){Thread.currentThread().interrupt();}
  return 0;
 }
 public static FileDescriptor[] pipe() throws ErrnoException {throw new ErrnoException();}
 public static int fcntlInt(FileDescriptor fd,int cmd,int value) throws ErrnoException {throw new ErrnoException();}
 public static void close(FileDescriptor fd) throws ErrnoException {}
}
""",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    classes = out / "classes"
    classes.mkdir()
    sources = [ROOT / "jailbreak-providers/android/src/main/java/dev/maplesu/manager/jailbreak" / name
               for name in ("RootShellLease.java", "LeaseProtocol.java")]
    sources.append(ROOT / "scripts/tests/fixtures/PendingLeaseSourceHostTest.java")
    identity = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in [*sources, Path(__file__).resolve()]}
    for name, content in STUBS.items():
        path = out / "fixtures" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        sources.append(path)
    commands = [
        [str(native_toolchain.jdk_tool("javac")), "--release", "17", "-encoding", "UTF-8",
         "-d", str(classes), *map(str, sources)],
        [str(native_toolchain.jdk_tool("java")), "-cp", str(classes),
         "dev.maplesu.manager.jailbreak.PendingLeaseSourceHostTest"],
    ]
    results = []
    for index, command in enumerate(commands):
        run = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=45)
        log = run.stdout + run.stderr
        (out / f"step-{index}.log").write_bytes(log)
        print(log.decode("utf-8", errors="replace"), end="")
        results.append({"argv": command, "exitCode": run.returncode})
        if run.returncode:
            break
    unchanged = all(hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest
                    for path, digest in identity.items())
    (out / "RESULT.json").write_text(json.dumps({"sources": identity, "commands": results,
        "sourceUnchanged": unchanged, "deviceValidated": False,
        "boundary": "Android sockets/poll are fixtures; actual PendingLease wait and timeout run"},
        indent=2) + "\n", encoding="utf-8")
    return run.returncode if unchanged else 1


if __name__ == "__main__":
    raise SystemExit(main())
