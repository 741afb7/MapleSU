package dev.maplesu.manager.runtime.ultra
import dev.maplesu.manager.workmode.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.After
import org.junit.Test
class MigrationRegression {
 @Before fun reset(){Thread.interrupted();Fixture.reset()}
 @After fun finish(){Thread.interrupted()}
 private val context get()=Fixture.context
 private fun oldRequirement(){
  val token=UltraSdkUpgradeRequirement.beginObservation()
  UltraSdkUpgradeRequirement.observe(token,NativeReceipt("get_installed_maplesu_environment_version",fields=mapOf("version" to "5.0.4")),NativeReceipt("get_sdk_version",fields=mapOf("version" to "5.2.1")))
 }
 @Test fun actualOldSdkReadIsVisibleAndRequiresHomeUpgrade(){
  val facts=UltraEnvironmentUpgrade.readFacts(context)
  assertEquals("5.0.4",facts.installedVersion);assertTrue(facts.running)
  assertEquals("5.0.4",UltraSdkUpgradeRequirement.current()?.installedVersion)
  val reads=Fixture.clients.filter{it.first=="get_installed_maplesu_environment_version"}
  assertEquals(2,reads.size);assertNull(reads[0].second.legacyCredentialFingerprint);assertNotNull(reads[1].second.legacyCredentialFingerprint)
 }
 @Test fun currentSdkIgnoresHistoricalLegacyInput(){
  Fixture.modernAvailable=true;Fixture.owner=UltraRuntimeClient.ManagerOwnerIdentity(10498,10,"current");Fixture.snapshotOwner=Fixture.owner
  val facts=UltraEnvironmentUpgrade.readFacts(context)
  assertEquals("5.2.1",facts.installedVersion);assertNull(UltraSdkUpgradeRequirement.current())
  assertTrue(Fixture.clients.all{it.second.legacyCredentialFingerprint==null})
 }
 @Test fun currentVersionAcceptingLegacyCompatibilityDoesNotRequireUpgrade(){
  Fixture.installed="5.2.1"
  assertEquals("5.2.1",UltraEnvironmentUpgrade.readFacts(context).installedVersion)
  assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun currentVersionAcceptingLegacyCompatibilityReleasesAnOldRequirement(){
  oldRequirement();Fixture.installed="5.2.1";Fixture.identityReadback=true
  assertEquals("5.2.1",UltraEnvironmentUpgrade.readFacts(context).installedVersion)
  assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun currentVersionReleasesAnOldRequirementWithoutWaitingForIdentity(){
  oldRequirement();Fixture.modernAvailable=true
  Fixture.owner=UltraRuntimeClient.ManagerOwnerIdentity(10498,10,"current");Fixture.snapshotOwner=Fixture.owner
  var requiredAtIdentity:String?="not-called"
  Fixture.onCall={op,_->if(op=="helper")requiredAtIdentity=UltraSdkUpgradeRequirement.current()?.installedVersion}
  assertEquals("5.2.1",UltraEnvironmentUpgrade.readFacts(context).installedVersion)
  assertNull(requiredAtIdentity)
  assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun modernVersionAndIdentityReadbackRetireAnAlreadyConfirmedUpgradeRequirement(){
  oldRequirement();Fixture.modernAvailable=true;Fixture.identityReadback=true
  Fixture.owner=UltraRuntimeClient.ManagerOwnerIdentity(10498,10,"current");Fixture.snapshotOwner=Fixture.owner
  assertEquals("5.2.1",UltraEnvironmentUpgrade.readFacts(context).installedVersion)
  assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun historicalIdentityDoesNotChangeTheActualCurrentVersionResult(){
  oldRequirement();Fixture.modernAvailable=true;Fixture.cachedIdentityReadback=true
  Fixture.owner=UltraRuntimeClient.ManagerOwnerIdentity(10498,10,"current");Fixture.snapshotOwner=Fixture.owner
  assertEquals("5.2.1",UltraEnvironmentUpgrade.readFacts(context).installedVersion)
  assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun confirmedOldVersionPublishesBeforeTheIdentityRead(){
  var requiredAtIdentity:String?=null
  Fixture.onCall={op,_->if(op=="helper")requiredAtIdentity=UltraSdkUpgradeRequirement.current()?.installedVersion}
  UltraEnvironmentUpgrade.readFacts(context)
  assertEquals("5.0.4",requiredAtIdentity)
  assertEquals("5.0.4",UltraSdkUpgradeRequirement.current()?.installedVersion)
 }
 @Test fun transportFailureDoesNotSelectLegacyOrCreateALock(){
  Fixture.modernError="MAPLESU_SDK_BUSY"
  val facts=UltraEnvironmentUpgrade.readFacts(context)
  assertNull(facts.installedVersion);assertNull(UltraSdkUpgradeRequirement.current())
  assertTrue(Fixture.clients.all{it.second.legacyCredentialFingerprint==null})
 }
 @Test fun noCredentialDoesNotBlockTheActualModernUpgradeRequest(){
  context.getSharedPreferences("maplesu-ultra",0).edit().remove("rootKey").remove("keyVerified").remove("keyVerifiedFor").commit()
  assertEquals(UltraEnvironmentUpgrade.Result.FAILED,UltraEnvironmentUpgrade.installBundled(context))
  assertTrue(Fixture.calls.contains("prepare"));assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun migrationSubmitsOnceWithLegacyAndReadsBackModernBeforeUnlock(){
  oldRequirement()
  assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED,UltraEnvironmentUpgrade.installBundled(context))
  assertEquals(1,Fixture.calls.count{it=="install"})
  for(op in listOf("prepare","install"))assertNotNull(op,Fixture.clients.first{it.first==op}.second.legacyCredentialFingerprint)
  for(op in listOf("verify","whitelist"))assertNull(op,Fixture.clients.first{it.first==op}.second.legacyCredentialFingerprint)
  assertTrue(Fixture.calls.indexOf("install")<Fixture.calls.indexOf("verify"));assertTrue(Fixture.calls.contains("persist"))
  assertNull(UltraSdkUpgradeRequirement.current());assertTrue(Fixture.calls.contains("clear-legacy"))
 }
 @Test fun aNewActivationAfterVerifiedMigrationKeepsItsOwnUpgradeRequirement(){
  oldRequirement();var changed=false
  Fixture.onCall={op,_->if(op=="clear-legacy"){
   ModeRuntime.activation=ModeActivation.Active(WorkMode.LITE);oldRequirement();changed=true
  }}
  assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED,UltraEnvironmentUpgrade.installBundled(context))
  assertTrue(changed);assertEquals("5.0.4",UltraSdkUpgradeRequirement.current()?.installedVersion)
  assertEquals(1,Fixture.calls.count{it=="install"})
 }
 @Test fun failedInstallIdentityKeepsItsRealFailureButDoesNotGateTheCurrentVersionRead(){
  oldRequirement();Fixture.verify=false
  assertEquals(UltraEnvironmentUpgrade.Result.FAILED,UltraEnvironmentUpgrade.installBundled(context))
  assertFalse(Fixture.calls.contains("clear-legacy"));assertFalse(Fixture.calls.contains("whitelist"))
  assertEquals(1,Fixture.calls.count{it=="install"})
  assertEquals("5.2.1",UltraEnvironmentUpgrade.readFacts(context).installedVersion)
  assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun successfulLegacyInstallWithoutCurrentOwnerDoesNotUnlock(){
  oldRequirement();Fixture.activateModern=false
  assertEquals(UltraEnvironmentUpgrade.Result.FAILED,UltraEnvironmentUpgrade.installBundled(context))
  assertNotNull(UltraSdkUpgradeRequirement.current());assertFalse(Fixture.calls.contains("clear-legacy"))
 }
 @Test fun nativeUnknownCommitIsNotReplayedThroughAnotherClient(){
  oldRequirement();Fixture.submitError="ERR_COMMIT_REPLY_UNKNOWN";Fixture.submitUnknown=true
  assertEquals(UltraEnvironmentUpgrade.Result.FAILED,UltraEnvironmentUpgrade.installBundled(context))
  assertEquals(UltraEnvironmentUpgrade.Result.REFUSED,UltraEnvironmentUpgrade.installBundled(context))
  assertEquals(1,Fixture.calls.count{it=="install"});assertNotNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun activationChangeDuringReadNeverPublishesLegacyFacts(){
  Fixture.onCall={op,client->if(op=="get_installed_maplesu_environment_version"&&client.legacyCredentialFingerprint!=null)ModeRuntime.activation=ModeActivation.Active(WorkMode.LITE)}
  val facts=UltraEnvironmentUpgrade.readFacts(context)
  assertTrue(facts.readUnknown);assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun cancellationBeforeSubmissionKeepsOriginalFailure(){
  val cancelled=java.util.concurrent.CancellationException("cancel-version")
  Fixture.onCall={op,_->if(op=="get_installed_maplesu_environment_version")throw cancelled}
  assertSame(cancelled,assertThrows(java.util.concurrent.CancellationException::class.java){UltraEnvironmentUpgrade.installBundled(context)})
  assertFalse(Fixture.calls.contains("install"))
 }
 @Test fun nativeFailureRetainsItsCodeAndNeverPretendsToUpgrade(){
  oldRequirement();Fixture.submitError="ERR_NATIVE_INSTALL_DENIED"
  assertEquals(UltraEnvironmentUpgrade.Result.FAILED,UltraEnvironmentUpgrade.installBundled(context))
  assertTrue(UltraEnvironmentUpgrade.lastFailureReason.orEmpty(),UltraEnvironmentUpgrade.lastFailureReason.orEmpty().contains("ERR_NATIVE_INSTALL_DENIED"))
  assertTrue(UltraEnvironmentUpgrade.lastFailureReason.orEmpty(),UltraEnvironmentUpgrade.lastFailureReason.orEmpty().contains("-23"))
  assertNotNull(UltraSdkUpgradeRequirement.current());assertFalse(Fixture.calls.contains("verify"))
 }
 @Test fun knownUnsubmittedPreparationFailureCanBeRetriedExplicitly(){
  oldRequirement();Fixture.legacyAvailable=false
  assertEquals(UltraEnvironmentUpgrade.Result.FAILED,UltraEnvironmentUpgrade.installBundled(context))
  assertFalse(Fixture.calls.contains("install"))
  Fixture.legacyAvailable=true
  assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED,UltraEnvironmentUpgrade.installBundled(context))
  assertEquals(1,Fixture.calls.count{it=="install"});assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun bootChangeDuringRouteSelectionStopsBeforeWriting(){
  Fixture.onCall={op,_->if(op=="get_installed_maplesu_environment_version")Fixture.boot="boot-2"}
  assertEquals(UltraEnvironmentUpgrade.Result.REFUSED,UltraEnvironmentUpgrade.installBundled(context))
  assertFalse(Fixture.calls.contains("install"))
 }
 @Test fun removedLegacyCredentialDuringSelectionStopsBeforeWriting(){
  Fixture.onCall={op,client->if(op=="get_installed_maplesu_environment_version"&&client.legacyCredentialFingerprint!=null)
   context.getSharedPreferences("maplesu-ultra",0).edit().remove("rootKey").commit()}
  assertEquals(UltraEnvironmentUpgrade.Result.REFUSED,UltraEnvironmentUpgrade.installBundled(context))
  assertFalse(Fixture.calls.contains("install"))
 }
 @Test fun unknownReadReleasesAnAlreadyConfirmedUpgradeRequirement(){
  oldRequirement();Fixture.modernError="MAPLESU_SDK_BUSY"
  assertNull(UltraEnvironmentUpgrade.readFacts(context).installedVersion)
  assertNull(UltraSdkUpgradeRequirement.current())
 }
 @Test fun unavailableCurrentVersionAfterVerifiedUpgradeLeavesBusinessUnlocked(){
  oldRequirement();Fixture.onCall={op,_->if(op=="verify")Fixture.modernError="MAPLESU_SDK_BUSY"}
  assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED,UltraEnvironmentUpgrade.installBundled(context))
  assertNull(UltraSdkUpgradeRequirement.current());assertEquals(1,Fixture.calls.count{it=="install"})
 }
 @Test fun kernelMigrationRemainsTheFirstRealStage(){
  oldRequirement();Fixture.kernelRequired=true;Fixture.carrierPartition="boot"
  assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED,UltraEnvironmentUpgrade.installBundled(context))
  assertTrue(Fixture.calls.contains("kernel-install"));assertFalse(Fixture.calls.contains("install"));assertNotNull(UltraSdkUpgradeRequirement.current())
  assertNotNull(Fixture.rebootTask)
 }
}
