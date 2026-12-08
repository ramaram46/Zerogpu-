# ZeroGPU — Run AI on Your PC Without GPU

**ZeroGPU lets you compress and run AI models on your own computer — no expensive GPU, no cloud, no credit card.**

[![GitHub stars](https://img.shields.io/github/stars/YOUR_USERNAME/zerogpu?style=for-the-badge&logo=github)](https://github.com/YOUR_USERNAME/zerogpu)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)
[![Docker](https://img.shields.io/badge/Docker-Ready-blue.svg?style=for-the-badge&logo=docker)](https://hub.docker.com/)
[![Pure CPU](https://img.shields.io/badge/CPU-Only-green.svg?style=for-the-badge)](https://github.com/YOUR_USERNAME/zerogpu)

---

## 🎯 What is ZeroGPU?

ZeroGPU is free software that lets you:
- **Compress** big AI models (from Hugging Face) into smaller sizes
- **Run** AI chat on your own PC
- **Use** an API just like OpenAI, but on your computer

No GPU needed. No internet needed after download. No monthly fees.

---

## 💻 Works on Your PC

| Your Computer | Works? |
|--------------|--------|
| Windows 10/11 | ✅ Yes (Docker Desktop) |
| MacBook / Mac | ✅ Yes (Docker Desktop) |
| Linux (Ubuntu, etc.) | ✅ Yes (Docker) |

---

## 📥 How to Download and Run (3 Steps)

### Step 1: Download
Go to the **Releases** section of this GitHub repo and download:
- **zerogpu-production.zip**

### Step 2: Extract and Open
1. Right-click the zip file → **Extract All**
2. Open the folder
3. You will see: `Dockerfile`, `backend/`, `frontend/`, `engine/`, `.env.example`

### Step 3: Run with Docker
Open Terminal (Mac/Linux) or Command Prompt/PowerShell (Windows) in that folder and type:

```bash
# Build the software
docker build -t zerogpu .

# Run it on your computer
docker run -d -p 7860:7860 zerogpu
```

Then open your browser and go to:
```
http://localhost:7860
```

That's it! Your own AI server is running on your PC.

---

## 🔐 Simple Login

- **Sign Up:** Just type your email and password
- **Login:** Email and password
- **API Key:** You get one automatically after login — copy it and use it in your code

No admin panel. No complex setup. No extra checkboxes.

---

## 📦 What You Get

| Feature | What It Means |
|---------|---------------|
| 🖥️ Pure CPU | Works on normal computers, no graphics card needed |
| 📦 Model Compression | Makes big AI models small and fast |
| 💬 Chat API | Talk to AI like ChatGPT, but on your PC |
| 💾 Saves Data | Your models and keys stay saved even if you restart PC |
| 🐳 Docker | One command to install and run |

---

## 📄 License

**MIT License** — Free for everyone. Use it however you want.

---

## 📬 Contact

- **Email:** ramaramsuthar46@gmail.com
- **GitHub Issues:** Report bugs or ask questions here

---

**Made for everyone who wants AI without expensive hardware.**
