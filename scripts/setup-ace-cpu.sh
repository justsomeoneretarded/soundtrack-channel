#!/usr/bin/env bash
set -euo pipefail

root="$RUNNER_TEMP/ace-step-cpu"
revision=ca1e85fe9430179831e6bc6be790c332190a3866
git init -q "$root"
git -C "$root" fetch -q --depth 1 https://github.com/ace-step/ACE-Step-1.5.git "$revision"
git -C "$root" checkout -q --detach FETCH_HEAD
# Select the CPU builds of the same PyTorch release pinned by upstream.
python -m pip install --index-url https://download.pytorch.org/whl/cpu \
  'torch==2.10.0' 'torchvision==0.25.0' 'torchaudio==2.10.0'
sed -i 's/+cu128//g' "$root/pyproject.toml"
python -m pip install "$root/acestep/third_parts/nano-vllm" "$root"

cd "$root"
export ACESTEP_DEVICE=cpu ACESTEP_INIT_LLM=false ACESTEP_USE_FLASH_ATTENTION=false
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
nohup python -m acestep.api_server --host 127.0.0.1 --port 8001 >"$RUNNER_TEMP/ace-step.log" 2>&1 </dev/null &
pid=$!
for attempt in {1..180}; do
  if curl -fsS --max-time 3 http://127.0.0.1:8001/health >/dev/null 2>&1; then
    exit 0
  fi
  if ! kill -0 "$pid" 2>/dev/null; then break; fi
  sleep 5
done
echo "::error::ACE-Step did not start on the hosted CPU runner."
exit 1
