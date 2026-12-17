[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^https://')]
    [string]$BaseUrl
)

$ErrorActionPreference = "Stop"
$BaseUrl = $BaseUrl.TrimEnd('/')

function Invoke-Check {
    param(
        [string]$Path,
        [int[]]$ExpectedStatuses
    )

    try {
        $response = Invoke-WebRequest -Uri "$BaseUrl$Path" -Method Get -MaximumRedirection 0 -SkipHttpErrorCheck
        $statusCode = [int]$response.StatusCode
    }
    catch {
        if ($_.Exception.Response -and $_.Exception.Response.StatusCode) {
            $statusCode = [int]$_.Exception.Response.StatusCode
        }
        else {
            throw
        }
    }
    if ($statusCode -notin $ExpectedStatuses) {
        throw "$Path returned HTTP $statusCode; expected $($ExpectedStatuses -join ' or ')."
    }
    Write-Host "PASS $Path -> HTTP $statusCode"
}

function Assert-AssetContains {
    param(
        [string]$Path,
        [string]$ExpectedText
    )

    $response = Invoke-WebRequest -Uri "$BaseUrl$Path" -Method Get -SkipHttpErrorCheck
    $content = if ($response.Content -is [byte[]]) {
        [System.Text.Encoding]::UTF8.GetString($response.Content)
    } else {
        [string]$response.Content
    }
    if ([int]$response.StatusCode -ne 200 -or -not $content.Contains($ExpectedText)) {
        $references = [regex]::Matches($content, 'fleetGlass\.css[^"''\s<]*|layout\.css[^"''\s<]*|clamp\([^)]*\)') |
            Select-Object -First 8 | ForEach-Object { $_.Value }
        throw "$Path did not serve the expected release asset (HTTP $($response.StatusCode), $($content.Length) characters; found: $($references -join ', '))."
    }
    Write-Host "PASS $Path -> current release asset"
}

function Assert-GoogleOAuthConfigured {
    param([string]$Path)
    $path = $Path
    $nullDevice = if ($IsWindows) { "NUL" } else { "/dev/null" }
    $result = @(& curl `
        --silent `
        --show-error `
        --output $nullDevice `
        --write-out "%{http_code}`n%{redirect_url}" `
        "$BaseUrl$path")
    if ($LASTEXITCODE -ne 0 -or $result.Count -lt 2) {
        throw "$path could not be checked for its Google OAuth redirect."
    }
    $statusCode = [int]$result[0]
    $location = [string]$result[1]
    if (
        $statusCode -ne 302 `
        -or $location -notmatch '^https://accounts\.google\.com/o/oauth2/v2/auth\?' `
        -or $location -notmatch '(?:[?&])hd=sahrdaya\.ac\.in(?:&|$)'
    ) {
        throw "$path is not configured for Google OAuth (HTTP $statusCode; redirect: $location)."
    }
    Write-Host "PASS $path -> Google OAuth authorization"
}

function Assert-AuthorsAnimationPolicy {
    $path = "/authors"
    $response = Invoke-WebRequest -Uri "$BaseUrl$path" -Method Get -SkipHttpErrorCheck
    $content = [string]$response.Content
    $script = [regex]::Match($content, '<script>([\s\S]*?)</script>')
    if ([int]$response.StatusCode -ne 200 -or -not $script.Success) {
        throw "$path did not serve its embedded animation script."
    }
    $scriptBytes = [System.Text.Encoding]::UTF8.GetBytes($script.Groups[1].Value)
    $scriptHash = [Convert]::ToBase64String([System.Security.Cryptography.SHA256]::HashData($scriptBytes))
    $policy = [string]($response.Headers["Content-Security-Policy"] -join ", ")
    if (-not $policy.Contains("'sha256-$scriptHash'")) {
        throw "$path CSP did not authorize its embedded animation script."
    }
    Write-Host "PASS $path -> embedded animations authorized by CSP"
}

Invoke-Check -Path "/health" -ExpectedStatuses @(200)
Invoke-Check -Path "/ready" -ExpectedStatuses @(200)
Invoke-Check -Path "/" -ExpectedStatuses @(200)
Invoke-Check -Path "/docs" -ExpectedStatuses @(404)
Invoke-Check -Path "/openapi.json" -ExpectedStatuses @(404)
Invoke-Check -Path "/api/routes" -ExpectedStatuses @(401, 403)
Assert-GoogleOAuthConfigured -Path "/api/auth/google/signup"
Assert-GoogleOAuthConfigured -Path "/api/auth/google/login"
Assert-AssetContains -Path "/" -ExpectedText "loginSplash.js?v=20261117blueglass2"
Assert-AssetContains -Path "/" -ExpectedText "auth.js?v=20261116googlelogin1"
Assert-AssetContains -Path "/" -ExpectedText "Continue with Google"
Assert-AssetContains -Path "/" -ExpectedText 'href="/api/auth/google/login"'
Assert-AssetContains -Path "/" -ExpectedText "rel=`"manifest`" href=`"/manifest.webmanifest`""
Assert-AssetContains -Path "/manifest.webmanifest" -ExpectedText '"display": "standalone"'
Assert-AssetContains -Path "/service-worker.js" -ExpectedText 'pathname.startsWith("/api/")'
Assert-AssetContains -Path "/service-worker.js" -ExpectedText '20261106-delete1'
Assert-AssetContains -Path "/offline.html" -ExpectedText "You’re offline"
Invoke-Check -Path "/static/assets/images/pwa-icon-192.png" -ExpectedStatuses @(200)
Assert-AssetContains -Path "/static/common/auth.js?v=20261116googlelogin1" -ExpectedText "account_not_found"
Assert-AssetContains -Path "/static/common/loginSplash.js?v=20261117blueglass2" -ExpectedText 'window.addEventListener("load"'
Assert-AssetContains -Path "/static/common/loginSplash.js?v=20261117blueglass2" -ExpectedText "login.css?v=20261117blueglass2"
Assert-AssetContains -Path "/static/common/login.css?v=20261117blueglass2" -ExpectedText ".google-login-link"
Assert-AssetContains -Path "/google-signup" -ExpectedText "googleSignup.js?v=20261103errors1"
Assert-AssetContains -Path "/static/common/googleSignup.js?v=20261103errors1" -ExpectedText "Spaces are not allowed"
Assert-AssetContains -Path "/dashboard" -ExpectedText "fleetGlass.css?v=20261103fleetglass7"
Assert-AssetContains -Path "/dashboard" -ExpectedText "bootstrap.js?v=20261217routebackup1"
Assert-AssetContains -Path "/dashboard" -ExpectedText "<title>Bus Tracker"
Assert-AssetContains -Path "/static/modules/css/fleetGlass.css?v=20261103fleetglass7" -ExpectedText ".modal:has(#official-pass-name)"
Assert-AssetContains -Path "/static/common/bootstrap.js?v=20261217routebackup1" -ExpectedText "router.js?v=20261217routebackup1"
Assert-AssetContains -Path "/static/common/router.js?v=20261217routebackup1" -ExpectedText "routeStudio.js?v=20261117geofence1"
Assert-AssetContains -Path "/static/common/router.js?v=20261217routebackup1" -ExpectedText "technicianDashboard.js?v=20261105pagination1"
Assert-AssetContains -Path "/static/common/router.js?v=20261217routebackup1" -ExpectedText "users.js?v=20261106delete1"
Assert-AssetContains -Path "/static/common/router.js?v=20261217routebackup1" -ExpectedText "traceAssignment.js?v=20261116providertrace1"
Assert-AssetContains -Path "/static/common/router.js?v=20261217routebackup1" -ExpectedText "stops.js?v=20261117busstops1"
Assert-AssetContains -Path "/static/common/router.js?v=20261217routebackup1" -ExpectedText "routes.js?v=20261217routebackup1"
Assert-AssetContains -Path "/static/modules/js/routes.js?v=20261217routebackup1" -ExpectedText "Export Full Backup"
Assert-AssetContains -Path "/static/modules/js/routeImport.js?v=20261217routebackup1" -ExpectedText "/api/routes/backup/restore"
Assert-AssetContains -Path "/static/modules/css/routes.css?v=20261217routebackup1" -ExpectedText ".route-import-wrapper"
Assert-AssetContains -Path "/static/modules/js/traceAssignment.js?v=20261116providertrace1" -ExpectedText "request('/provider-capture')"
Assert-AssetContains -Path "/static/modules/js/users.js?v=20261106delete1" -ExpectedText "let deletionPending = false"
Assert-AssetContains -Path "/static/modules/js/routeStudio.js?v=20261117geofence1" -ExpectedText "Recording remains armed in the background"
Assert-AssetContains -Path "/static/modules/js/routeStudio.js?v=20261117geofence1" -ExpectedText "New stop geofencing radius"
Assert-AssetContains -Path "/static/modules/js/routeStudio.js?v=20261117geofence1" -ExpectedText "Save to Routes"
Assert-AssetContains -Path "/static/common/studioMap.js?v=20261117geofence1" -ExpectedText "studio-stop-geofence-fill"
Assert-AssetContains -Path "/static/modules/js/technicianDashboard.js?v=20261105pagination1" -ExpectedText "data-audit-page"
Assert-AssetContains -Path "/static/modules/css/technicianDashboard.css?v=20261105pagination1" -ExpectedText ".tech-audit-table-wrap"
Assert-AssetContains -Path "/static/modules/css/routeStudio.css?v=20261117geofence1" -ExpectedText ".studio-new-stop-radius"
Assert-AssetContains -Path "/static/modules/js/stops.js?v=20261117busstops1" -ExpectedText "Stops by bus"
Assert-AssetContains -Path "/static/modules/js/stops.js?v=20261117busstops1" -ExpectedText "Delete from route"
Assert-AssetContains -Path "/static/modules/css/stops.css?v=20261117busstops1" -ExpectedText ".ordered-stop-list"
Assert-AssetContains -Path "/static/modules/js/adminTrackUpdates.js?v=20261105cardreset1" -ExpectedText "Reset to first stop"
Assert-AssetContains -Path "/static/modules/js/live_tracking.js?v=20261125bussearch1" -ExpectedText "fleetBusSearch"
Assert-AssetContains -Path "/static/modules/js/adminTrackingService.js?v=20261125bussearch1" -ExpectedText "filterFleetBusCards"
Assert-AssetContains -Path "/static/modules/css/live_tracking.css?v=20261125bussearch1" -ExpectedText ".live-bus-search-control"
Assert-AssetContains -Path "/static/modules/css/live_tracking.css?v=20261125bussearch1" -ExpectedText ".track-route-reset"
Assert-AssetContains -Path "/static/modules/js/studentSidebar.js?v=20261103authors2" -ExpectedText "Meet the creators"
Assert-AssetContains -Path "/static/common/router.js?v=20261103providerdelay1" -ExpectedText "studentTracking.js?v=20261103providerdelay1"
Assert-AssetContains -Path "/static/modules/js/studentTracking.js?v=20261103providerdelay1" -ExpectedText "LAST GPS RECEIVED"
Assert-AssetContains -Path "/static/modules/css/studentTracking.css?v=20261103providerdelay1" -ExpectedText ".student-tracking-delay-card.is-delayed"
Assert-AssetContains -Path "/static/common/layout.css?v=20261102loader2" -ExpectedText ".page-loader__logo"
Assert-AssetContains -Path "/authors" -ExpectedText "Meet the Creators | BusTrack"
Assert-AssetContains -Path "/authors" -ExpectedText "KL 03 AA 2007"
Assert-AuthorsAnimationPolicy

Write-Host "Read-only deployment verification passed."
