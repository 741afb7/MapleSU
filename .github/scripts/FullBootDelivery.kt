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
 val plan=requireNotNull((prepared.variant as? UltraKernelGeneratedAsset)?.plan)
 val raw=UltraKernelPlan.readKernel(source)
 val actual=UltraKernelPlan.readKernel(candidate.image)
 check(plan.apply(raw).kernel.contentEquals(actual)) {"FINAL_BOOT_KERNEL_DIFFERS_FROM_GENERATED_PLAN"}
 File(out,"candidate.kernel").writeBytes(actual)
 File(out,"PLAN.spec").writeText(plan.specText())
 File(out,"PLAN-RECORDS.json").writeText(buildJsonArray {
  plan.records.forEach { r ->add(buildJsonObject{put("role",r.role);put("offset",r.offset);put("bytes",r.length)})}
 }.toString())
 val restored=requireNotNull(UltraKernelOriginalRecovery(assets).recoverImageBoundExactInput(candidate.image,File(out,"exact-recovery")))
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
