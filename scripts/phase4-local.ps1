param(
    [string]$Judge = "ollama:qwen2.5:3b",
    [string]$OllamaUrl = "http://127.0.0.1:11439",
    [string]$Controls = "data/phase4-controls.json",
    [string]$Output = "data/phase4-rerun.json"
)
$ErrorActionPreference = "Stop"
$env:OLLAMA_URL = $OllamaUrl
$env:OLLAMA_NUM_CTX = "4096"
$env:OLLAMA_NUM_PREDICT = "384"
$env:ANSWER_MODEL = "ollama:qwen2.5:0.5b"
$env:CITATION_JUDGE_MODEL = $env:ANSWER_MODEL
$env:EMBEDDING_MODEL = "ollama:nomic-embed-text"
$env:RERANK_MODEL = "cross-encoder:.deps/phase2-minilm"
$env:RRF_DENSE_WEIGHT = "0.7"
$env:RRF_SPARSE_WEIGHT = "0.3"
$env:RETRIEVAL_CONFIDENCE_THRESHOLD = "0.5"
$python = ".deps/verify-env/Scripts/python.exe"
foreach ($artifact in @($Controls, $Output)) {
    $directory = Split-Path -Parent $artifact
    if ($directory) {
        New-Item -ItemType Directory -Force -Path $directory | Out-Null
    }
}
& $python -m scripts.calibrate_judge --judge $Judge --output $Controls
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m scripts.evaluate run --demo-corpus --pilot --dataset evaluation/ai-source-checked.jsonl --chunk-size 128 --overlap 24 --judge $Judge --output $Output
exit $LASTEXITCODE
