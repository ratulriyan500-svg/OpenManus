# ফোন থেকে OpenManus চালানোর গাইড (Codespaces)

OpenManus হলো একটা ফ্রি, open-source AI agent — Grok Bot-এর মতোই ওকে কাজ দিলে ও নিজে নিজে browser চালিয়ে, খুঁজে, ধাপে ধাপে কাজটা করে দেয়। এটা চলবে GitHub Codespaces-এ — মানে GitHub-এর ফ্রি cloud computer-এ, আপনার ফোন শুধু পর্দা হিসেবে কাজ করবে। মডেল হিসেবে থাকবে আপনার নিজের **ফ্রি Gemini key** — কোনো কার্ড লাগবে না, টাকা লাগবে না।

---

## ধাপ ১ — Codespace খুলুন

1. ফোনের browser-এ **github.com** খুলুন, নিজের account (**ratulriyan500-svg**) দিয়ে sign in থাকুন।
2. আপনার **OpenManus** নামের fork করা repo-টা খুলুন (Repositories তালিকায় পাবেন)।
3. সবুজ **`< > Code`** বাটনে চাপ দিন।
4. **Codespaces** ট্যাবে যান → **Create codespace on main** চাপ দিন।
5. একটু অপেক্ষা করুন — প্রথমবার ২–৫ মিনিট লাগতে পারে। নিচে একটা **Terminal** (কালো লেখা লেখার জায়গা) সহ পুরো editor খুলে যাবে। Setup নিজে নিজেই চলবে (devcontainer সেটা করে দেবে)।

> Terminal না দেখলে: উপরের মেনু (☰) → **Terminal → New Terminal**।

## ধাপ ২ — Setup চালান (শুধু প্রথমবার)

Terminal-এ ঠিক এই লাইনটা লিখে Enter দিন:

```
bash setup.sh
```

এটা দরকারি সব software আর browser (Chromium) বসিয়ে দেবে। ৩–৬ মিনিট লাগতে পারে, শুধু অপেক্ষা করুন — শেষে "Done!" লেখা আসবে।

## ধাপ ৩ — আপনার Gemini key বসান (সবচেয়ে জরুরি ধাপ)

1. বাম পাশের file তালিকায় **config** ফোল্ডার খুলুন → **config.toml** ফাইলে চাপ দিন।
2. ফাইলে দুই জায়গায় লেখা আছে: `YOUR_GEMINI_API_KEY`
3. দুটো জায়গাতেই ওই লেখা মুছে **আপনার নিজের Gemini API key** paste করুন (যেটা Hisab Pro app-এ ব্যবহার করেন)।
4. **Ctrl+S** দিয়ে save করুন (ফোনে editor-এর মেনু থেকেও save করা যায়)।

⚠️ **সতর্কতা:** key বসানো এই ফাইলটা কখনো কাউকে পাঠাবেন না, screenshot-এ key দেখাবেন না, আর GitHub-এ public করে push করবেন না।

## ধাপ ৪ — Agent চালান

Terminal-এ লিখুন:

```
python main.py
```

`Enter your prompt:` লেখা এলে আপনার কাজটা লিখুন — ইংরেজিতে লিখলে সবচেয়ে ভালো ফল পাবেন। যেমন:

```
Research 5 Facebook pages in Bangladesh that sell panjabi and have no website, and make a list with their names and follower counts.
```

Agent ধাপে ধাপে কাজ করবে, Terminal-এই দেখতে পাবেন ও কী করছে। থামাতে চাইলে **Ctrl+C** চাপুন।

## ধাপ ৫ — Codespaces-এর ফ্রি সময় আর বন্ধ হওয়া নিয়ে

- Codespaces ফ্রি account-এ **মাসে নির্দিষ্ট পরিমাণ ফ্রি ঘণ্টা** দেয় (সাধারণত মাসে 60 ঘণ্টা, 2-core machine-এ)।
- কাজ না করলে Codespace **নিজে থেকে থেমে যায়** (সাধারণত 30 মিনিট idle থাকলে) — ভয়ের কিছু নেই, **আপনার ফাইল আর config থেকে যায়**, কিছু মুছে যায় না।
- আবার চালু করতে: github.com → আপনার repo → **Code → Codespaces** → আগের Codespace-টায় চাপ দিলেই আবার খুলবে।
- ফ্রি ঘণ্টা বাঁচাতে কাজ শেষে নিজে বন্ধ করে দিন: github.com/codespaces → Codespace-এর পাশে **⋯ → Stop codespace**।

## সমস্যা হলে

- **`python main.py`-তে key নিয়ে error:** config.toml-এ key ঠিকমতো বসেছে কিনা আর save হয়েছে কিনা দেখুন (ধাপ ৩)।
- **Browser নিয়ে error:** আবার `bash setup.sh` চালান — এটা বারবার চালানো নিরাপদ।
- **Codespace খুলছে না / জায়গা নেই:** পুরোনো অদরকারি Codespace মুছে দিন github.com/codespaces থেকে।
