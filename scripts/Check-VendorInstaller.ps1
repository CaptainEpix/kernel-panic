param(
    [Parameter(Mandatory)][string]$Path,
    [Parameter(Mandatory)][ValidateSet('QNX', 'VMware', 'Python')][string]$Product,
    [ValidatePattern('^[a-fA-F0-9]{64}$')][string]$VendorSha256
)

$file = Get-Item -LiteralPath $Path -ErrorAction SilentlyContinue
if (!$file -or $file.PSIsContainer -or $file.Extension -notin @('.exe', '.msi')) {
    Write-Error 'Select an existing EXE or MSI acquired from the official vendor.'
    exit 2
}

$signature = Get-AuthenticodeSignature -FilePath $file.FullName
$expected = @{
    QNX = @{ Publisher = 'QNX|BlackBerry'; Product = 'QNX|Software Center' }
    VMware = @{ Publisher = 'VMware|Broadcom'; Product = 'VMware|Workstation' }
    Python = @{ Publisher = 'Python Software Foundation'; Product = 'Python' }
}[$Product]
$productInfo = "$($file.VersionInfo.ProductName) $($file.VersionInfo.FileDescription)"
$matchesSignature = $signature.Status -eq 'Valid' -and
    $signature.SignerCertificate.Subject -match $expected.Publisher -and
    $productInfo -match $expected.Product

if ($VendorSha256) {
    if ((Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne $VendorSha256) {
        Write-Error 'SHA-256 differs from the vendor value. Get a fresh copy from the vendor.'
        exit 2
    }
    Write-Host 'SHA-256 matches the supplied vendor checksum. Confirm it came from the official page for this exact build.'
}
if (!$matchesSignature) {
    Write-Warning 'Expected Authenticode publisher and product could not both be confirmed.'
    Write-Warning 'Compare the installer with the vendor-published checksum or obtain verification from the vendor.'
    if (!$VendorSha256) { exit 2 }
} else {
    Write-Host 'Valid Authenticode signature and expected product metadata.'
}
Write-Host 'Open the verified installer yourself so you can review its options and license terms.'
