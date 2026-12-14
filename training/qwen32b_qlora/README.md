# Qwen2.5-VL-32B QLoRA Training Pipeline (Kalshi 15m BTC)

## 1. Local Dataset Prep (Already Ready)
Builds time-ordered, leak-free `train.jsonl` (80%), `val.jsonl` (10%), and `test.jsonl` (10%) from `backend/data/kalshi_btc15m_history.jsonl`:

```bash
python training/qwen32b_qlora/build_dataset.py
```

## 2. Create the GCP VM (Once GPU Quota Is Approved)
Recommended: `g2-standard-24` (`2x NVIDIA L4 24GB`, `96 GiB RAM`) in `us-east4` (or `us-east1`), Spot for training (~`$1.06/hr`):

```bash
gcloud compute instances create btc-qwen32b-train \
  --project=gen-lang-client-0020468385 \
  --zone=us-east4-a \
  --machine-type=g2-standard-24 \
  --provisioning-model=SPOT \
  --instance-termination-action=STOP \
  --maintenance-policy=TERMINATE \
  --image-family=ubuntu-2204-lts \
  --image-project=ubuntu-os-cloud \
  --boot-disk-size=250GB \
  --boot-disk-type=pd-ssd \
  --accelerator=type=nvidia-l4,count=2
```

*(If NVIDIA drivers aren't preinstalled on `ubuntu-2204-lts`, use `--image-family=pytorch-latest-gpu --image-project=deeplearning-platform-release` instead.)*

## 3. Upload & Train
```bash
gcloud compute scp --recurse training/qwen32b_qlora btc-qwen32b-train:~/ --zone=us-east4-a
gcloud compute ssh btc-qwen32b-train --zone=us-east4-a
bash ~/qwen32b_qlora/setup_vm.sh
cd ~/qwen32b_qlora && source ~/qwen_env/bin/activate
python train_qlora.py --train-file data/train.jsonl --val-file data/val.jsonl
```
