# Optional Assistant model

The default ROM model remains Qwen2.5 0.5B. The optional [Qwen2.5 1.5B Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/blob/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf) is staged locally and excluded from Git. See Qwen.LICENSE. To reproduce the local file in this directory, run

```sh
f=qwen2.5-1.5b-instruct-q4_k_m.gguf
curl -fL "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/91cad51170dc346986eccefdc2dd33a9da36ead9/$f" -o "$f.part" &&
echo "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e  $f.part" | sha256sum -c - &&
mv -n "$f.part" "$f"
```

After installing the updated Assistant, copy the GGUF to a document provider the phone can access. Choose Setup → Local models → Import 1.5B GGUF. Keep at least 1.4 GB free for the private copy in addition to any local source file. The app checks the exact length and SHA-256 before activating the model. Removing the private copy preserves the original document. The separate model file is excluded from chat backups.
