# Carrier-to-SDK boot continuation regression

Run `python manager/src/test/resources/boot-protection-continuation-jvm/run.py --out OUT`. Uses the existing pinned Kotlin/JVM cache (`GRADLE_USER_HOME`), JDK17+ and no device. The output directory must be new. The same command runs on Linux and Windows after Gradle has populated the pinned dependencies.

Compiles complete production `UltraInstallTransactions`, real `UltraEnvironmentAction` shared lock and `AuthorizationTransactionLock`, plus exact complete Upgrade resume/reconciliation/record/cancel/finish/submission-read methods and AutoSetup result projection. Android preferences, downstream SDK submit/verification, signing-only unused dependencies, activation and RootKey cleanup are explicit fixtures. The StockInstallFlow final-producer→retain wiring is separately checked.

Covers both reboots in the carrier→SDK Boot→post-boot verification flow, unknown writes, rollback, wrong digest, interrupted two-store handoff, late results after SDK submit/completion, actual resume→reconcile→old finish versus new handoff under the production locks, same-worker reentrancy, SDK reservation before stage write, read-only version checks retaining submission identity, historical kernel status competing with claimed SDK ownership, cancellation and explicit deadlines. The fixture does not clear device flags, execute SDK/native installation, or establish hardware acceptance.

The direct resume entry is additionally tested with an already-interrupted caller, interruption during the actual shared-lock wait, and deadline expiration while waiting. Cancellation type/code and interrupt flag are retained; SDK calls and persisted operation changes remain zero.
