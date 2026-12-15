package dev.maplesu.manager.runtime.ultra
import android.content.Context
import java.io.File
import dev.maplesu.manager.ultrakernel.UltraKernelSpec
private var checks=0
private var failures=0
private fun expect(value:Boolean,name:String){checks++;if(!value){failures++;println("FAIL $name")}}
fun main(args:Array<String>){
 val context=Context();val upgrade=context.getSharedPreferences("ultra-env-upgrade",0)
 fun oldVerify(){
  upgrade.values.clear();upgrade.edit().putString("fullInstallCarrierBoot","boot-old-carrier")
   .putString("fullInstallEnvironmentBoot","boot-old-env").putString("fullInstallStage","VERIFY")
   .putString("submittedBootId","boot-old-env").commit()
 }
 fun reset(){Fixture.boot="boot-write";Fixture.installs=0;Fixture.verifies=0;Fixture.prepares=0;Fixture.protected=true;Fixture.verifyHook=null;oldVerify()}
 reset()
 val unknown=UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(unknown==UltraEnvironmentUpgrade.Result.FAILED&&Fixture.installs==0,"unknown-old-submission-never-replayed")
 reset();val image=File(args[0],"candidate.img");image.writeText("actual-new-carrier-fixture")
 val hash=UltraKernelSpec.sha256(image)
 UltraInstallTransactions.retainCandidate(context,image,hash,"new-task")
 UltraInstallTransactions.observe(context,"new-task","REBOOT_REQUIRED",hash)
 expect(upgrade.getString("fullInstallCarrierBoot",null)=="boot-write","verified-write-hands-carrier-boot-to-sdk-continuation")
 expect(upgrade.getString("fullInstallStage",null)=="INSTALL","verified-write-supersedes-read-only-old-verify")
 val beforeBoot=UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(beforeBoot==null&&Fixture.installs==0,"wait-for-written-image-reboot-before-sdk-install")
 Fixture.boot="boot-new-image"
 val resumed=UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(resumed==UltraEnvironmentUpgrade.Result.SUBMITTED&&Fixture.installs==1,"new-carrier-boot-submits-one-actual-sdk-Boot-preparation")
 expect(Fixture.prepares==1&&!Fixture.protected,"sdk-protocol-preparation-is-reached-not-helper-flag-edits")
 UltraInstallTransactions.observe(context,"new-task","BOOT_IMAGE_VERIFIED",hash)
 expect(upgrade.getString("fullInstallStage",null)=="VERIFY","late-duplicate-write-readback-does-not-reset-sdk-stage")
 UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(Fixture.installs==1,"same-environment-submission-zero-replay")
 Fixture.boot="boot-sdk-restarted"
 expect(UltraEnvironmentUpgrade.resumeFullInstall(context)==UltraEnvironmentUpgrade.Result.SUBMITTED&&
  Fixture.installs==1&&Fixture.verifies==1&&upgrade.getString("fullInstallStage",null)==null,
  "sdk-second-reboot-read-only-verification-completes-actual-continuation")
 UltraInstallTransactions.observe(context,"new-task","BOOT_IMAGE_VERIFIED",hash)
 expect(upgrade.getString("fullInstallStage",null)==null&&Fixture.installs==1,
  "sdk-completion-followed-by-late-carrier-readback-stays-finished")
 reset();UltraInstallTransactions.retainCandidate(context,image,hash,"unknown-write")
 UltraInstallTransactions.observe(context,"unknown-write","RECOVERY_REQUIRED",hash)
 Fixture.boot="boot-after-unknown"
 UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(Fixture.installs==0,"unknown-native-write-cannot-arm-sdk-install")

 reset();UltraInstallTransactions.retainCandidate(context,image,hash,"rolled-back")
 UltraInstallTransactions.observe(context,"rolled-back","REBOOT_REQUIRED",hash)
 UltraInstallTransactions.observe(context,"rolled-back","ROLLED_BACK",hash)
 expect(upgrade.getString("fullInstallStage",null)!="INSTALL","known-rollback-closes-only-unsubmitted-sdk-handoff")
 Fixture.boot="boot-after-rollback";UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(Fixture.installs==0,"rolled-back-carrier-zero-sdk-submit")
 reset();UltraInstallTransactions.retainCandidate(context,image,hash,"write-reply-lost")
 val tx=context.getSharedPreferences("ultra-install-transaction",0)
 tx.commits=false
 try { UltraInstallTransactions.observe(context,"write-reply-lost","REBOOT_REQUIRED",hash) }catch(expected:IllegalStateException){}
 expect(upgrade.getString("fullInstallStage",null)=="INSTALL","sdk-handoff-survives-interrupted-local-committed-store")
 tx.commits=true;Fixture.boot="boot-after-reply-loss";UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(Fixture.installs==1,"retained-write-handoff-progresses-once-after-process-death")
 UltraInstallTransactions.observe(context,"write-reply-lost","BOOT_IMAGE_VERIFIED",hash)
 expect(upgrade.getString("fullInstallStage",null)=="VERIFY","late-first-local-commit-readback-does-not-rearm-sdk")
 upgrade.edit().remove("fullInstallCarrierBoot").remove("fullInstallEnvironmentBoot").remove("fullInstallStage").commit()
 tx.edit().putBoolean("committed",false).commit()
 UltraInstallTransactions.observe(context,"write-reply-lost","BOOT_IMAGE_VERIFIED",hash)
 expect(upgrade.getString("fullInstallStage",null)==null,"finished-task-receipt-isolates-late-known-readback")
 reset();UltraInstallTransactions.retainCandidate(context,image,hash,"wrong-digest")
 try {UltraInstallTransactions.observe(context,"wrong-digest","REBOOT_REQUIRED","f".repeat(64))}catch(expected:IllegalStateException){}
 expect(upgrade.getString("fullInstallStage",null)=="VERIFY","changed-candidate-never-arms-sdk-install")
 reset();UltraInstallTransactions.retainCandidate(context,image,hash,"pending-sdk-then-rollback")
 UltraInstallTransactions.observe(context,"pending-sdk-then-rollback","REBOOT_REQUIRED",hash)
 Fixture.boot="boot-sdk-pending";UltraEnvironmentUpgrade.resumeFullInstall(context)
 val submitted=upgrade.getString("submittedBootId",null)
 UltraInstallTransactions.observe(context,"pending-sdk-then-rollback","RESTORED",hash)
 expect(upgrade.getString("fullInstallStage",null)=="VERIFY"&&upgrade.getString("submittedBootId",null)==submitted,
  "rollback-never-erases-an-already-submitted-sdk-operation")

 // Enter the real resume -> reconcile lock -> verification boundary -> exact finish path.
 reset();UltraInstallTransactions.retainCandidate(context,image,hash,"new-race-task")
 val held=java.util.concurrent.CountDownLatch(1);val release=java.util.concurrent.CountDownLatch(1)
 val threadFailure=java.util.concurrent.atomic.AtomicReference<Throwable?>()
 Fixture.verifyHook={current ->
  // Pause after the exact final current() decision, before the real finish mutation.
  check(current());held.countDown();check(release.await(10,java.util.concurrent.TimeUnit.SECONDS))
  // A synchronous SDK carrier callback reenters Env -> Tx while the other observer queues.
  UltraInstallTransactions.observe(context,"new-race-task","RECOVERY_REQUIRED",hash)
  UltraEnvironmentUpgrade.fixtureFinishOld(context)
  UltraEnvironmentUpgrade.Result.SUBMITTED
 }
 val oldVerifier=Thread {
  try {check(UltraEnvironmentUpgrade.resumeFullInstall(context)==UltraEnvironmentUpgrade.Result.SUBMITTED)}
  catch(error:Throwable){threadFailure.set(error)}
 }.apply{isDaemon=true}
 oldVerifier.start();check(held.await(3,java.util.concurrent.TimeUnit.SECONDS))
 val newRecord=Thread{try{UltraInstallTransactions.observe(context,"new-race-task","REBOOT_REQUIRED",hash)}catch(error:Throwable){threadFailure.set(error)}}.apply{isDaemon=true}
 newRecord.start()
 val limit=System.nanoTime()+2_000_000_000
 while(newRecord.isAlive&&!environmentUpgradeTransactionLock.hasQueuedThread(newRecord)&&System.nanoTime()<limit)Thread.sleep(1)
 expect(environmentUpgradeTransactionLock.hasQueuedThread(newRecord),"known-new-handoff-queues-behind-real-old-sdk-transaction")
 release.countDown();oldVerifier.join(3000);newRecord.join(3000)
 expect(!oldVerifier.isAlive&&!newRecord.isAlive&&threadFailure.get()==null,"shared-lock-order-completes-without-deadlock")
 expect(upgrade.getString("fullInstallStage",null)=="INSTALL"&&upgrade.getString("fullInstallCarrierBoot",null)=="boot-write",
  "actual-old-sdk-finish-cannot-clear-new-carrier-handoff")
 // Interrupted process: a new SDK reservation exists, but the stage write never became visible.
 reset();upgrade.values.clear();UltraInstallTransactions.retainCandidate(context,image,hash,"sdk-reservation-before-stage")
 UltraInstallTransactions.observe(context,"sdk-reservation-before-stage","REBOOT_REQUIRED",hash)
 upgrade.edit().putString("submittedBootId","boot-sdk-claimed").commit()
 Fixture.boot="boot-after-claim"
 UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(Fixture.installs==0,"claimed-sdk-marker-with-install-stage-is-never-submitted-again")
 expect(Fixture.verifies==1&&upgrade.getString("fullInstallStage",null)=="VERIFY",
  "interrupted-sdk-stage-is-coordinated-read-only")
 reset();upgrade.values.clear();UltraInstallTransactions.retainCandidate(context,image,hash,"rollback-during-sdk-claim")
 UltraInstallTransactions.observe(context,"rollback-during-sdk-claim","REBOOT_REQUIRED",hash)
 upgrade.edit().putString("submittedBootId","boot-sdk-claimed").commit()
 UltraInstallTransactions.observe(context,"rollback-during-sdk-claim","RESTORED",hash)
 expect(upgrade.getString("submittedBootId",null)=="boot-sdk-claimed"&&upgrade.getString("fullInstallStage",null)=="VERIFY",
  "rollback-preserves-both-claimed-sdk-marker-and-its-read-only-continuation")
 Fixture.boot="boot-after-claim";UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(Fixture.installs==0&&Fixture.verifies==1,"post-rollback-unknown-sdk-is-read-not-replayed")

 reset();upgrade.values.clear();UltraInstallTransactions.retainCandidate(context,image,hash,"claimed-sdk-with-stale-kernel-status")
 UltraInstallTransactions.observe(context,"claimed-sdk-with-stale-kernel-status","REBOOT_REQUIRED",hash)
 upgrade.edit().putString("submittedBootId","boot-sdk-claimed").putString("lastPhase","kernel_verified")
  .putString("lastBoot","boot-write").commit()
 Fixture.boot="boot-after-claim";UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(Fixture.installs==0,"legacy-kernel-status-never-rearms-a-claimed-sdk-operation")
 expect(upgrade.getString("fullInstallStage",null)=="VERIFY","claimed-sdk-keeps-verify-ownership-over-historical-kernel-phase")

 // Ordinary version/upgrade observation must not erase the only submitted SDK identity.
 reset();upgrade.values.clear();UltraInstallTransactions.retainCandidate(context,image,hash,"claim-survives-version-read")
 UltraInstallTransactions.observe(context,"claim-survives-version-read","REBOOT_REQUIRED",hash)
 upgrade.edit().putString("submittedBootId","boot-sdk-claimed").commit()
 Fixture.boot="boot-after-claim"
 expect(!UltraEnvironmentUpgrade.fixtureSubmittedThisBoot(context)&&upgrade.getString("submittedBootId",null)=="boot-sdk-claimed",
  "new-boot-version-read-retains-original-sdk-submission-marker")
 UltraEnvironmentUpgrade.resumeFullInstall(context)
 expect(Fixture.installs==0&&Fixture.verifies==1&&upgrade.getString("fullInstallStage",null)=="VERIFY",
  "version-read-followed-by-resume-never-replays-unknown-sdk-submit")
 reset();upgrade.values.clear();UltraInstallTransactions.retainCandidate(context,image,hash,"claim-read-rollback")
 UltraInstallTransactions.observe(context,"claim-read-rollback","REBOOT_REQUIRED",hash)
 upgrade.edit().putString("submittedBootId","boot-sdk-claimed").commit();Fixture.boot="boot-after-claim"
 UltraEnvironmentUpgrade.fixtureSubmittedThisBoot(context)
 UltraInstallTransactions.observe(context,"claim-read-rollback","RESTORED",hash)
 expect(upgrade.getString("fullInstallStage",null)=="VERIFY"&&upgrade.getString("submittedBootId",null)=="boot-sdk-claimed",
  "rollback-after-version-read-retains-complete-sdk-coordination")
 reset();upgrade.values.clear();UltraInstallTransactions.retainCandidate(context,image,hash,"claimed-same-boot")
 UltraInstallTransactions.observe(context,"claimed-same-boot","REBOOT_REQUIRED",hash)
 upgrade.edit().putString("submittedBootId","boot-sdk-claimed").commit();Fixture.boot="boot-sdk-claimed"
 expect(UltraEnvironmentUpgrade.resumeFullInstall(context)==null&&Fixture.installs==0&&Fixture.verifies==0,
  "claimed-sdk-same-boot-waits-for-its-original-reboot")
 expect(upgrade.getString("fullInstallStage",null)=="VERIFY"&&upgrade.getString("fullInstallEnvironmentBoot",null)=="boot-sdk-claimed",
  "claimed-sdk-wait-retains-original-operation-boot")
 // Reentrant same-worker SDK/native callbacks are admitted without a lock-order inversion.
 reset();UltraInstallTransactions.retainCandidate(context,image,hash,"sdk-same-worker")
 environmentUpgradeTransactionLock.lock()
 try{UltraInstallTransactions.observe(context,"sdk-same-worker","REBOOT_REQUIRED",hash)}finally{environmentUpgradeTransactionLock.unlock()}
 expect(upgrade.getString("fullInstallStage",null)=="INSTALL","same-worker-sdk-native-observer-is-reentrant")
 // An expired or interrupted wait never changes the retained operation.
 reset();UltraInstallTransactions.retainCandidate(context,image,hash,"observer-interrupted")
 Thread.currentThread().interrupt()
 var interruptedCode:String?=null
 try{UltraInstallTransactions.observe(context,"observer-interrupted","REBOOT_REQUIRED",hash)}catch(error:IllegalStateException){interruptedCode=error.message}
 val retainedInterrupt=Thread.interrupted()
 expect(interruptedCode=="SU_AUTH_LOCK_INTERRUPTED"&&retainedInterrupt&&!tx.getBoolean("committed",false)&&upgrade.getString("fullInstallStage",null)=="VERIFY",
  "interrupted-observer-retains-original-marker-and-interruption")
 reset();UltraInstallTransactions.retainCandidate(context,image,hash,"observer-deadline")
 dev.maplesu.manager.runtime.PageReadDeadline.fixtureDeadline.set(System.nanoTime()-1)
 var expiredCode:String?=null
 try{UltraInstallTransactions.observe(context,"observer-deadline","REBOOT_REQUIRED",hash)}catch(error:IllegalStateException){expiredCode=error.message}
 finally{dev.maplesu.manager.runtime.PageReadDeadline.fixtureDeadline.remove()}
 expect(expiredCode=="SU_AUTH_LOCK_DEADLINE_EXCEEDED"&&!tx.getBoolean("committed",false)&&upgrade.getString("fullInstallStage",null)=="VERIFY",
  "expired-observer-retains-original-operation-without-sdk-call")

 // The direct AutoSetup resume entry preserves cancellation instead of projecting REFUSED.
 fun pendingResume(task:String){
  reset();upgrade.values.clear();UltraInstallTransactions.retainCandidate(context,image,hash,task)
  UltraInstallTransactions.observe(context,task,"REBOOT_REQUIRED",hash);Fixture.boot="resume-next-boot"
 }
 pendingResume("resume-already-interrupted")
 val beforeInterruptedUpgrade=upgrade.all;val beforeInterruptedTx=tx.all
 Thread.currentThread().interrupt()
 var resumeInterrupted:Throwable?=null
 try{UltraEnvironmentUpgrade.resumeFullInstall(context)}catch(error:Throwable){resumeInterrupted=error}
 val resumeInterruptFlag=Thread.interrupted()
 expect(resumeInterrupted is java.util.concurrent.CancellationException&&resumeInterrupted?.message=="SU_AUTH_LOCK_INTERRUPTED",
  "resume-already-interrupted-propagates-cancellation-code")
 expect(resumeInterruptFlag&&Fixture.installs==0&&Fixture.verifies==0&&upgrade.all==beforeInterruptedUpgrade&&tx.all==beforeInterruptedTx,
  "resume-already-interrupted-preserves-flag-and-operation-with-zero-sdk-calls")
 pendingResume("resume-queue-interrupted")
 val beforeQueueUpgrade=upgrade.all;val beforeQueueTx=tx.all
 val queuedError=java.util.concurrent.atomic.AtomicReference<Throwable?>()
 val queuedFlag=java.util.concurrent.atomic.AtomicBoolean()
 val queuedResume=Thread{
  try{UltraEnvironmentUpgrade.resumeFullInstall(context)}catch(error:Throwable){queuedError.set(error)}
  finally{queuedFlag.set(Thread.currentThread().isInterrupted)}
 }.apply{isDaemon=true}
 environmentUpgradeTransactionLock.lock()
 try{
  queuedResume.start();val queueLimit=System.nanoTime()+2_000_000_000
  while(queuedResume.isAlive&&!environmentUpgradeTransactionLock.hasQueuedThread(queuedResume)&&System.nanoTime()<queueLimit)Thread.sleep(1)
  expect(environmentUpgradeTransactionLock.hasQueuedThread(queuedResume),"resume-interruption-exercises-real-lock-wait")
  queuedResume.interrupt();queuedResume.join(3000)
 }finally{environmentUpgradeTransactionLock.unlock()}
 expect(!queuedResume.isAlive&&queuedError.get() is java.util.concurrent.CancellationException&&queuedError.get()?.message=="SU_AUTH_LOCK_INTERRUPTED",
  "resume-interrupted-during-lock-wait-propagates-cancellation-code")
 expect(queuedFlag.get()&&Fixture.installs==0&&Fixture.verifies==0&&upgrade.all==beforeQueueUpgrade&&tx.all==beforeQueueTx,
  "resume-queue-interruption-preserves-flag-and-operation-with-zero-sdk-calls")
 pendingResume("resume-queue-deadline")
 val beforeDeadlineUpgrade=upgrade.all;val beforeDeadlineTx=tx.all
 val deadlineResult=java.util.concurrent.atomic.AtomicReference<UltraEnvironmentUpgrade.Result?>()
 val deadlineError=java.util.concurrent.atomic.AtomicReference<Throwable?>()
 val deadlineFlag=java.util.concurrent.atomic.AtomicBoolean()
 val deadlineResume=Thread{
  dev.maplesu.manager.runtime.PageReadDeadline.fixtureDeadline.set(System.nanoTime()+100_000_000)
  try{deadlineResult.set(UltraEnvironmentUpgrade.resumeFullInstall(context))}catch(error:Throwable){deadlineError.set(error)}
  finally{deadlineFlag.set(Thread.currentThread().isInterrupted);dev.maplesu.manager.runtime.PageReadDeadline.fixtureDeadline.remove()}
 }.apply{isDaemon=true}
 environmentUpgradeTransactionLock.lock()
 try{deadlineResume.start();deadlineResume.join(3000)}finally{environmentUpgradeTransactionLock.unlock()}
 expect(!deadlineResume.isAlive&&deadlineError.get()==null&&deadlineResult.get()==UltraEnvironmentUpgrade.Result.REFUSED,
  "resume-expired-lock-budget-retains-existing-refused-result")
 expect(!deadlineFlag.get()&&Fixture.installs==0&&Fixture.verifies==0&&upgrade.all==beforeDeadlineUpgrade&&tx.all==beforeDeadlineTx,
  "resume-deadline-preserves-operation-and-interrupt-state-with-zero-sdk-calls")
 val failed=UltraEnvironmentAutoSetup.resumedInstallResult(UltraEnvironmentUpgrade.Result.FAILED,false)
 expect(failed?.reason!="SDK_UPGRADE_PENDING","completed-helper-failure-not-projected-as-pending")
 println("checks=$checks failures=$failures");if(failures>0)throw IllegalStateException("CONTINUATION_FAILED:$failures")
}
