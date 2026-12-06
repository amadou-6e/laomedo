# Modes: BackendsAndSources (11 files, 20MiB/file), NativeWheels (locked candidate plan, <=500 files, 64MiB/file, <=512MiB total) or CoreOverrides (exactly PyJWT 2.15.1 and truststore 0.10.4 universal wheels from official PyPI HTTPS metadata, 20MiB/file). All are data-only: nothing is installed, imported or built. The integrated 336 descriptor is coordinator assembly, not an acquisition.
param(
 [Parameter(Mandatory=$true)][string]$PlanPath,
 [Parameter(Mandatory=$true)][string]$OutputDirectory,
 [ValidateSet('BackendsAndSources','NativeWheels','CoreOverrides')][string]$Mode='BackendsAndSources'
)
$ErrorActionPreference='Stop'
$acquisitionRoot=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../..')).Replace('\','/')
$acquisitionOutput=[IO.Path]::GetFullPath($OutputDirectory).Replace('\','/')
# Owned outputs: this checkout's .local, or exactly the approved public D: scratch root (C: is full).
$acquisitionLocal=$acquisitionOutput -match ('^'+[regex]::Escape($acquisitionRoot)+'/\.local/r2-inputs-[0-9a-f]{32}$')
$acquisitionOnScratch=$acquisitionOutput -match '^D:/LaomedoScratch/preservation-286-[0-9a-f]{8}-[0-9a-f]{32}/r2-inputs-[0-9a-f]{32}$'
if(-not ($acquisitionLocal -or $acquisitionOnScratch)){throw 'Output outside owned scope'}
if(Test-Path -LiteralPath $acquisitionOutput){throw 'Output exists; inspect retained run'}
$acquisitionParentPath=[IO.Path]::GetDirectoryName($acquisitionOutput)
if(-not (Test-Path -LiteralPath $acquisitionParentPath -PathType Container)){throw 'Output parent missing'}
$acquisitionCheck=Get-Item -LiteralPath $acquisitionParentPath
while($acquisitionCheck){
 if($acquisitionCheck.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Linked output parent refused'}
 $acquisitionCheck=$acquisitionCheck.Parent
}
$acquisitionPlan=Get-Content -LiteralPath $PlanPath -Raw|ConvertFrom-Json
if($acquisitionPlan.lock_sha256 -ne '05a1b07666e3342047587c8bf0badb42ac46ec2680b56da9ca9a65da03b941f8'){throw 'Lock plan identity refused'}
$acquisitionCoreRevision='fc216dd7de80e70af068c634cabfc8f60c8a7e7a'
$acquisitionCoreRequirements='35725143a7a1135be32be8151ac136fdffd04af0cd38781f454c51d4e08b268b'
if($Mode -eq 'CoreOverrides' -and ($acquisitionPlan.core_revision -cne $acquisitionCoreRevision -or $acquisitionPlan.core_requirements_sha256 -cne $acquisitionCoreRequirements)){throw 'Core source identity refused'}
$acquisitionRequired=[ordered]@{'cuid'='0.4';'ibm-cos-sdk'='2.14.3';'ibm-cos-sdk-core'='2.14.3';'ibm-cos-sdk-s3transfer'='2.14.3';'packaging'='24.2';'pluggy'='1.6.0';'setuptools'='83.0.0';'wheel'='0.47.0'}
$acquisitionArtifacts=[Collections.Generic.List[object]]::new()
if($Mode -eq 'CoreOverrides'){
 # No locked artifacts: both wheels come only from the metadata step below.
} elseif($Mode -eq 'NativeWheels'){
 if($acquisitionPlan.records.Count -lt 1 -or $acquisitionPlan.records.Count -gt 500){throw 'Native candidate count refused'}
 foreach($record in $acquisitionPlan.records){
  if($record.artifacts.Count -ne 1 -or $record.artifacts[0].kind -ne 'wheel'){throw 'Native candidate shape refused'}
  $item=$record.artifacts[0]
  if($item.hash -notmatch '^sha256:[0-9a-f]{64}$'){throw 'Native candidate digest refused'}
  $acquisitionArtifacts.Add([pscustomobject]@{name=$record.name;version=$record.version;filename=$item.filename;url=$item.url;sha256=$item.hash.Substring(7);size=[long]$item.size;hash_root='native_lock'})
 }
 if(($acquisitionArtifacts|Measure-Object -Property size -Sum).Sum -gt 512*1024*1024){throw 'Native candidate total bound'}
} else { foreach($acquisitionName in $acquisitionRequired.Keys){
 $acquisitionRows=@($acquisitionPlan.records|Where-Object{$_.name -eq $acquisitionName -and $_.version -eq $acquisitionRequired[$acquisitionName]})
 if($acquisitionRows.Count -ne 1){throw 'Missing or ambiguous locked package'}
 $acquisitionKind=if($acquisitionName -in @('cuid','ibm-cos-sdk','ibm-cos-sdk-core','ibm-cos-sdk-s3transfer')){'sdist'}else{'wheel'}
 $acquisitionChoices=@($acquisitionRows[0].artifacts|Where-Object{$_.kind -eq $acquisitionKind})
 if($acquisitionChoices.Count -ne 1){throw 'Missing or ambiguous locked artifact'}
 $acquisitionItem=$acquisitionChoices[0]
 $acquisitionArtifacts.Add([pscustomobject]@{name=$acquisitionName;version=$acquisitionRequired[$acquisitionName];filename=$acquisitionItem.filename;url=$acquisitionItem.url;sha256=$acquisitionItem.hash.Substring(7);size=[long]$acquisitionItem.size;hash_root='native_lock'})
} }
New-Item -ItemType Directory -Path $acquisitionOutput|Out-Null
$acquisitionState=[ordered]@{status='started';mode=$Mode;source_revision='fec71dca901949c09ed4d63315804337cd2eb13d';lock_sha256=$acquisitionPlan.lock_sha256;plan_sha256=(Get-FileHash -LiteralPath $PlanPath).Hash.ToLowerInvariant();artifacts=@();metadata=@();package_execution=$false;review_deferred_by_human=$true}
if($Mode -eq 'CoreOverrides'){$acquisitionState['core_revision']=$acquisitionCoreRevision;$acquisitionState['core_requirements_sha256']=$acquisitionCoreRequirements}
[IO.File]::WriteAllText("$acquisitionOutput/state.json",($acquisitionState|ConvertTo-Json -Depth 9),[Text.UTF8Encoding]::new($false))
$acquisitionHandler=[Net.Http.HttpClientHandler]::new()
$acquisitionHandler.AllowAutoRedirect=$false
$acquisitionHandler.UseProxy=$false
$acquisitionHandler.UseCookies=$false
$acquisitionHandler.UseDefaultCredentials=$false
$acquisitionClient=[Net.Http.HttpClient]::new($acquisitionHandler)
$acquisitionClient.Timeout=[TimeSpan]::FromSeconds(45)
$acquisitionDeadline=[DateTime]::UtcNow.AddMinutes(8)

function Read-PublicBytes([string]$Address,[long]$Limit){
 $uri=[Uri]$Address
 if($uri.Scheme -ne 'https' -or $uri.Host -notin @('pypi.org','files.pythonhosted.org') -or -not $uri.IsDefaultPort -or $uri.UserInfo -or $uri.Query -or $uri.Fragment){throw 'Public HTTPS address refused'}
 if($uri.Host -eq 'pypi.org' -and $uri.AbsolutePath -notmatch '^/pypi/[a-z0-9-]+(?:/[0-9A-Za-z.+-]+)?/json$'){throw 'Metadata path refused'}
 if($uri.Host -eq 'files.pythonhosted.org' -and -not $uri.AbsolutePath.StartsWith('/packages/')){throw 'Artifact path refused'}
 if([DateTime]::UtcNow -ge $acquisitionDeadline){throw 'Acquisition deadline'}
 $response=$null;$stream=$null;$buffered=[IO.MemoryStream]::new()
 $cancel=[Threading.CancellationTokenSource]::new([TimeSpan]::FromSeconds(45))
 try{
  $response=$acquisitionClient.GetAsync($uri,[Net.Http.HttpCompletionOption]::ResponseHeadersRead,$cancel.Token).GetAwaiter().GetResult()
  if([int]$response.StatusCode -ne 200){throw 'Public HTTP response refused'}
  $declared=$response.Content.Headers.ContentLength
  if($declared -and $declared -gt $Limit){throw 'Response exceeds byte bound'}
  $stream=$response.Content.ReadAsStreamAsync($cancel.Token).GetAwaiter().GetResult()
  $chunk=[byte[]]::new(65536)
  while($true){
   if([DateTime]::UtcNow -ge $acquisitionDeadline){throw 'Acquisition deadline'}
   $count=$stream.ReadAsync($chunk,0,$chunk.Length,$cancel.Token).GetAwaiter().GetResult()
   if($count -eq 0){break}
   if($buffered.Length+$count -gt $Limit){throw 'Response exceeds byte bound'}
   $buffered.Write($chunk,0,$count)
  }
  return ,$buffered.ToArray()
 } finally {
  if($stream){$stream.Dispose()};if($response){$response.Dispose()};$buffered.Dispose();$cancel.Dispose()
 }
}

try{
 $metadataSelections=if($Mode -eq 'BackendsAndSources'){@(@('hatchling','1.27.0'),@('pathspec','0.12.1'),@('trove-classifiers',''))}elseif($Mode -eq 'CoreOverrides'){@(@('pyjwt','2.15.1'),@('truststore','0.10.4'))}else{@()}
 foreach($selection in $metadataSelections){
  $name=$selection[0];$version=$selection[1]
  $address=if($version){"https://pypi.org/pypi/$name/$version/json"}else{"https://pypi.org/pypi/$name/json"}
  $raw=Read-PublicBytes $address (8*1024*1024)
  $metadata=[Text.UTF8Encoding]::new($false,$true).GetString($raw)|ConvertFrom-Json -Depth 80
  if($metadata.info.name.Replace('_','-').ToLowerInvariant() -ne $name -or ($version -and $metadata.info.version -ne $version)){throw 'Metadata identity refused'}
  $version=$metadata.info.version
  if($version -notmatch '^[0-9][0-9A-Za-z.+-]{0,80}$'){throw 'Metadata version refused'}
  $candidates=@($metadata.urls|Where-Object{$_.packagetype -eq 'bdist_wheel' -and $_.filename -like '*-py3-none-any.whl' -and -not $_.yanked})
  if($candidates.Count -ne 1){throw 'Universal backend wheel ambiguous'}
  $item=$candidates[0]
  $acquisitionArtifacts.Add([pscustomobject]@{name=$name;version=$version;filename=$item.filename;url=$item.url;sha256=$item.digests.sha256;size=[long]$item.size;hash_root='pypi_https_metadata'})
  $acquisitionState.metadata+=@([pscustomobject]@{name=$name;version=$version;source=$address;response_sha256=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($raw)).ToLowerInvariant();requires_python=$metadata.info.requires_python;requires_dist=$metadata.info.requires_dist})
 }
 foreach($item in $acquisitionArtifacts){
  $fileLimit=if($Mode -eq 'NativeWheels'){64*1024*1024}else{20*1024*1024}
  if($item.filename -notmatch '^[A-Za-z0-9_.+!-]{1,250}\.(whl|tar\.gz)$' -or $item.sha256 -notmatch '^[0-9a-f]{64}$' -or $item.size -lt 1 -or $item.size -gt $fileLimit){throw 'Artifact descriptor refused'}
  if($item.name -eq 'hatchling' -and $item.sha256 -ne 'd3a2f3567c4f926ea39849cdf924c7e99e6686c9c8e288ae1037c8fa2a5d937b'){throw 'Prior hatchling metadata changed'}
  $raw=Read-PublicBytes $item.url $item.size
  $sha=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($raw)).ToLowerInvariant()
  if($raw.Length -ne $item.size -or $sha -ne $item.sha256){throw 'Artifact size or hash mismatch'}
  $destination=[IO.File]::Open("$acquisitionOutput/$($item.filename)",[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
  try{$destination.Write($raw,0,$raw.Length);$destination.Flush($true)}finally{$destination.Dispose()}
  $acquisitionState.artifacts+=@($item)
 }
 if($Mode -eq 'CoreOverrides' -and ($acquisitionState.artifacts.Count -ne 2 -or $acquisitionState.metadata.Count -ne 2)){throw 'Core override count refused'}
 $acquisitionState.status='acquired_hash_verified'
} catch {
 $acquisitionState.status='refused_or_partial'
 throw 'Public input acquisition failed; retain state and inspect before another scope'
} finally {
 $acquisitionClient.Dispose()
 $receipt=[IO.File]::Open("$acquisitionOutput/result.json",[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
 try{$raw=[Text.UTF8Encoding]::new($false).GetBytes(($acquisitionState|ConvertTo-Json -Depth 12));$receipt.Write($raw,0,$raw.Length);$receipt.Flush($true)}finally{$receipt.Dispose()}
}
Write-Output ([pscustomobject]@{status=$acquisitionState.status;artifacts=$acquisitionState.artifacts.Count;metadata=$acquisitionState.metadata.Count;package_execution=$false}|ConvertTo-Json -Compress)
