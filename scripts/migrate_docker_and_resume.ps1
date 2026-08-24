# Migrate Docker WSL data to D: and resume compose stack (v3: ASCII-only for PS5.1)
$ErrorActionPreference = 'Continue'

$src = "$env:LOCALAPPDATA\Docker\wsl"
$dst = 'D:\docker\wsl'

# 0) Fully stop Docker Desktop and WSL VM (locked vhdx causes robocopy rc=16)
Get-Process | Where-Object { $_.Name -in @('Docker Desktop','com.docker.backend','com.docker.build','com.docker.dev-envs','wslhost','wslservice') } | Stop-Process -Force -Confirm:$false -ErrorAction SilentlyContinue
wsl --shutdown
Start-Sleep 3
"running wsl distros:"
wsl --list --running
"vmmem procs:"
Get-Process | Where-Object { $_.Name -like 'vmmem*' } | Select-Object Name, Id

# 1) Migrate (idempotent): verbose robocopy
if ((Test-Path $src) -and (-not (Get-Item $src -Force).LinkType)) {
  New-Item -ItemType Directory -Force $dst -ErrorAction Stop | Out-Null
  robocopy $src $dst /E /R:1 /W:2
  $rc = $LASTEXITCODE
  "robocopy rc=$rc"
  if ($rc -gt 7) { throw "robocopy failed rc=$rc (see output above)" }
  # verify key files landed before deleting source
  if (-not (Test-Path "$dst\disk\docker_data.vhdx")) { throw "dst vhdx missing, abort before deleting src" }
  Remove-Item $src -Recurse -Force -Confirm:$false
  cmd /c mklink /J $src $dst
} else {
  "skip move (already migrated or missing)"
}

# 2) Start Docker Desktop and wait for engine (max ~5 min)
$dd = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
if (-not (Test-Path $dd)) { throw "Docker Desktop.exe not found" }
Start-Process $dd
$ready = $false
foreach ($i in 1..60) {
  Start-Sleep 5
  docker info *> $null
  if ($LASTEXITCODE -eq 0) { $ready = $true; break }
}
if (-not $ready) { throw "docker engine not ready after 300s" }
"engine ready"

# 3) Resume stack
docker compose -f deploy/docker-compose.yml up -d opensearch litellm api rag-worker
docker compose -f deploy/docker-compose.yml ps --format "table {{.Name}}\t{{.Service}}\t{{.Status}}"
