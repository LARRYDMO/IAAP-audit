param(
    [Parameter(Mandatory=$true)][string]$PdfPath,
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [int[]]$PageNumbers = @(1),
    [uint32]$Width = 1400
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Data.Pdf.PdfDocument,Windows.Data.Pdf,ContentType=WindowsRuntime]
$null = [Windows.Data.Pdf.PdfPageRenderOptions,Windows.Data.Pdf,ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader,Windows.Storage.Streams,ContentType=WindowsRuntime]
$qaAsyncOperationBridge = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
$qaAsyncActionBridge = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and -not $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction'
} | Select-Object -First 1
function Wait-QaOperation($Operation, [Type]$ResultType) {
    $qaBridge = $qaAsyncOperationBridge.MakeGenericMethod($ResultType)
    $qaTask = $qaBridge.Invoke($null, @($Operation))
    return $qaTask.GetAwaiter().GetResult()
}
function Wait-QaAction($Action) {
    $qaTask = $qaAsyncActionBridge.Invoke($null, @($Action))
    $qaTask.GetAwaiter().GetResult() | Out-Null
}
$qaFile = Wait-QaOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($PdfPath)) ([Windows.Storage.StorageFile])
$qaDocument = Wait-QaOperation ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($qaFile)) ([Windows.Data.Pdf.PdfDocument])
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
Write-Output ('PDF pages: ' + $qaDocument.PageCount)
foreach ($qaPageNumber in $PageNumbers) {
    if ($qaPageNumber -lt 1 -or $qaPageNumber -gt $qaDocument.PageCount) { throw 'Page number is outside the PDF' }
    $qaPage = $qaDocument.GetPage([uint32]($qaPageNumber - 1))
    $qaStream = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
    try {
        $qaOptions = [Windows.Data.Pdf.PdfPageRenderOptions]::new()
        $qaOptions.DestinationWidth = $Width
        Wait-QaAction ($qaPage.RenderToStreamAsync($qaStream, $qaOptions))
        $qaReader = [Windows.Storage.Streams.DataReader]::new($qaStream.GetInputStreamAt(0))
        try {
            Wait-QaOperation ($qaReader.LoadAsync([uint32]$qaStream.Size)) ([uint32]) | Out-Null
            $qaBytes = New-Object byte[] ([int]$qaStream.Size)
            $qaReader.ReadBytes($qaBytes)
            $qaImagePath = Join-Path $OutputDirectory ('page-{0:D3}.png' -f $qaPageNumber)
            [System.IO.File]::WriteAllBytes($qaImagePath, $qaBytes)
            Write-Output $qaImagePath
        } finally { $qaReader.Dispose() }
    } finally { $qaPage.Dispose(); $qaStream.Dispose() }
}