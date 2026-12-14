<div align="center">

# 🎬 EditKaro — bolo aur video ban jaye

**Free, lightweight AI video editor you control by chatting in Hinglish.**
**Free, halka video editor jo aapki Hinglish baat samajhta hai.**

![EditKaro demo](docs/editkaro_demo.gif)

`gaane ki beat pe 12 sec ki reel banao, cinematic look, glow, text likho "Weekend Vibes ✨"` → 👇

<img src="docs/reel_output.gif" width="220" alt="Output reel">

⭐ Pasand aaye to **Star** zaroor karo, isse aur logon tak pahunchta hai.

</div>

CapCut + Premiere Pro + After Effects + DaVinci ke kaam ek jagah: clips jodna, gaane ki beat pe cut, transitions, color grading, motion, text, aur clips ka analysis.

- 💸 **Poora free:** ffmpeg (free video engine) + Google Gemini ka free API. Koi subscription nahi.
- 🪶 **Halka:** sirf Python + numpy + ffmpeg. 4 GB RAM wale PC pe bhi chalta hai.
- 👁️ **AI clips dekhta hai:** Gemini har clip ke kuch frames dekh ke samajhta hai kya ho raha hai aur sabse achhe moments kaunse hain.
- 🔍 **Khud check karta hai:** preview banne ke baad AI use dekh ke galtiyan pakadta hai aur theek karke naya preview banata hai.
- 🔒 **Videos aapke PC pe hi rehti hain.** Gemini ko sirf aapka message, clips ki jaankari aur kuch chhote frames (photo) jaate hain, poori video upload nahi hoti. Bina key ke offline mode mein kuch bhi bahar nahi jaata.

---

## 🚀 Shuru kaise karein (Windows) · Mac neeche dekho

1. Ye folder kahin bhi rakh do (jaise `Documents\EditKaro`).
2. **`start.bat` pe double-click karo.**
   - Pehli baar Python ya ffmpeg nahi mila, to wo khud install karega. Install ke baad window band karke `start.bat` dobara chalao.
3. Browser mein EditKaro khul jayega (`http://localhost:8765`).
4. **⚙️ Settings** mein free Gemini key daalo:
   - <https://aistudio.google.com/apikey> kholo → **Create API key** → copy → paste → Save.
   - Bina key ke bhi chalta hai (offline mode, simple commands).

## 🎥 Kaise use karein

1. **📂 Folder chuno** dabao aur apna clips wala folder select karo (ya **🎞️ Files chuno**). Clips copy nahi hoti, EditKaro unhe seedha aapke folder se padhta hai, isliye badi videos bhi turant aa jaati hain. Gaana (mp3) aur LUT (`.cube`) bhi isi tarah.
   - **🎯 Reference clip (optional):** koi reel ya video jaisa edit chahiye? Use Reference mein chuno aur **✨ Isi jaisa banao** dabao. EditKaro uski cut speed, transitions, size (9:16/16:9) aur color padh ke aapki clips ko waisa hi bana deta hai. Har clip apne aap analyze hoti hai: score /10, achha hissa kaunsa hai, andhera / blur / hilta hua.
2. Right side mein Hinglish mein bolo, jaise:
   - `clips analyze karo, kaunsi sabse achhi hai?`
   - `gaane ki beat pe 30 sec ki reel banao`
   - `cinematic color grading karo, thoda warm`
   - `sab clips ke beech smooth transitions`
   - `shuru mein title likho "Goa Trip 2026"`
   - `2nd clip slow motion karo aur zoom in`
   - `fast reel, har beat pe punch zoom aur flash`
   - `YouTube ke liye 16:9 bana do`
3. Edit hote hi **preview** apne aap banta hai. Timeline pe kisi block pe click karke khud bhi badal sakte ho: in/out, speed, motion, transition, order, delete.
4. Pasand aaye to **⬇ Export HD** dabao. 1080p MP4 Downloads mein aa jayegi, aur `project/out` folder mein bhi rahegi.

## ✨ Kya kya kar sakta hai

| Kaam | Kaise |
|---|---|
| Clip analysis | sharpness, light, motion, stability → score /10 + best hissa |
| 👁️ AI vision | Gemini frames dekh ke batata hai: kya scene hai, tags, best moments (score ke saath), kya kharab hai |
| 🔍 Self-review | free rule check (same shot lagatar, repeat moment) + AI preview dekh ke score deta hai aur galti sudharta hai (max 1 baar) |
| 🎯 Reference copy | kisi reel jaisa banao: uski cut speed, transitions, size, color aur gaana copy |
| Beat sync | gaane ka BPM + har beat dhoondhta hai, cut bilkul beat pe lagta hai |
| Auto edit | best shots chun ke energetic / reel / calm / cinematic style mein jodta hai |
| Transitions | fade, dissolve, slide, wipe, circle, zoom, blur, pixelize… 30+ |
| Color grading | cinematic, teal-orange, warm, cool, vintage, B&W, vivid, moody, film, pastel, neon, wedding + brightness / contrast / saturation / temperature + apna LUT |
| Motion | zoom in/out (Ken Burns), pan, beat punch-zoom, camera shake, speed ramp, reverse |
| Effects | vignette, film grain, letterbox, beat flash, glow, sharpen, blur background |
| Text | title / caption, fade / slide / pop animation, Hindi (Devanagari) bhi |
| Audio | gaana + clip ki awaaz mix, volume, fade out |
| Size | 9:16 reel, 16:9 YouTube, 1:1, 4:5 |

## ⚠️ Seedhi baat

- Ye After Effects jaisa keyframe-by-keyframe motion graphics tool nahi hai. Motion aur text animations ready-made presets hain.
- Gemini ki free limit roz ki hoti hai (aam use ke liye kaafi). Limit khatam ho jaye to offline mode chalta rahega.
- HD export mein video ki length ka lagbhag 2-4 guna time lagta hai, PC ki speed pe depend karta hai.

## 🛠️ Andar kya hai

- `engine.py`: ffmpeg filter graph, clip analysis (numpy), beat tracking (spectral flux + dynamic programming)
- `brain.py`: Gemini free API (JSON edit plan, vision, preview review) + offline Hinglish keyword parser
- `server.py`: local web server (sirf Python standard library)
- `ui/index.html`: editor ka screen

## 🍎 Mac pe

1. Folder download karo (Code → Download ZIP) aur kholo.
2. **`start.command`** pe double-click karo. Wo numpy, certificates aur ffmpeg khud le aata hai, phir EditKaro browser mein khol deta hai.
   - "unidentified developer" aaye to file pe right-click → **Open** → **Open**.
   - Pehli baar Terminal mein `chmod +x start.command` chalana pad sakta hai.

Linux pe: `pip install numpy`, ffmpeg install karo, phir `python3 server.py`.

## 🤝 Contribute

Issues aur PRs welcome hain. Naye Hinglish commands, looks, transitions ya ideas: issue khol do.

Banaya: [Akash](https://github.com/akash137731) (video editor + indie game dev) · X: [@akash127721](https://x.com/akash127721)

License: MIT
