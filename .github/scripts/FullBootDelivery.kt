package dev.maplesu.manager.ultrakernel
import java.io.File
import kotlinx.serialization.json.*
fun main(args:Array<String>) {
 val source=File(args[0])
 val assets=UltraKernelFileAssets(File(args[1]))
 val out=File(args[2]).also {check(it.mkdirs())}
 val originalHash=UltraKernelSpec.sha256(source)
 val flow=UltraKernelFlow(File(out,"workspace"),assets,false,assets) { boot ->
  UltraKernelFlow.artifactForKernelBoot(File(out,"catalog"), { path -> File(args[1],path).inputStream() },boot,assets)
 }
 val prepared=flow.prepareTarget(source,"generated",null,null) {println(it)}
 val candidate=flow.candidateForInstall(source,prepared)
 val raw=UltraKernelPlan.readKernel(source)
 val actual=UltraKernelPlan.readKernel(candidate.image)
 val plan=(prepared.variant as? UltraKernelGeneratedAsset)?.plan
 if (plan != null) {
  check(plan.apply(raw).kernel.contentEquals(actual)) {"FINAL_BOOT_KERNEL_DIFFERS_FROM_GENERATED_PLAN"}
  File(out,"PLAN.spec").writeText(plan.specText())
 } else {
  check(prepared.planOrigin == "KMI_BOOT_MODULE")
  check(raw.contentEquals(actual)) {"MODULE_ROUTE_CHANGED_KERNEL"}
  val disk=dev.maplesu.image.RamdiskInspector.inspect(candidate.image)
  check(!disk.malformed && disk.entries.any {it.path == ".maplesu_ultra/bridge.ko"})
 }
 File(out,"candidate.kernel").writeBytes(actual)
 val packed=dev.maplesu.image.BootImageInspector.inspect(candidate.image)
 candidate.image.inputStream().use {input ->
  check(input.skip(packed.ramdiskOffset)==packed.ramdiskOffset)
  File(out,"candidate.ramdisk").outputStream().use {output ->
   var remaining=packed.ramdiskSize
   val buffer=ByteArray(65536)
   while(remaining>0) {
    val count=input.read(buffer,0,minOf(remaining,buffer.size.toLong()).toInt())
    check(count>0);output.write(buffer,0,count);remaining-=count
   }
  }
 }
 val recovery=UltraKernelOriginalRecovery(assets)
 val restored=requireNotNull(if (plan != null)
  recovery.recoverImageBoundExactInput(candidate.image,File(out,"exact-recovery"))
 else recovery.recover(candidate.image,File(out,"workspace"),emptyList(),File(out,"exact-recovery")))
 check(restored.image.readBytes().contentEquals(source.readBytes()))
 check(UltraKernelSpec.sha256(source)==originalHash)
 File(out,"RESULT.json").writeText(buildJsonObject {
  put("passed",true);put("input",source.canonicalPath);put("inputSha256",originalHash)
  put("candidate",candidate.image.canonicalPath);put("candidateSha256",UltraKernelSpec.sha256(candidate.image))
  put("kernelRelease",candidate.kernelRelease);put("planOrigin",prepared.planOrigin)
  put("finalKernelMatchesPlan",true);put("exactRecoveryMatchesInput",true);put("originalUnchanged",true)
  put("deviceExecuted",false)
 }.toString())
 println("PASS boot-file-flow final-kernel-equals-plan exact-recovery input-unchanged")
}
