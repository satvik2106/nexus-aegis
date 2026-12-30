# One-command start: generates secrets on first run, builds and starts the stack.
Set-Location (Join-Path $PSScriptRoot '..')
python scripts/setup_env.py
if ($LASTEXITCODE -ne 0) { throw 'Could not create .env' }
# Docker reports progress on stderr; judge success by the exit code only.
docker compose up --build -d --wait 2>&1 | ForEach-Object { "$_" }
if ($LASTEXITCODE -ne 0) { throw 'docker compose failed; see: docker compose logs' }
Write-Host 'Web: http://localhost:3000   API docs: http://localhost:8000/api/docs   Mail: http://localhost:58025'
