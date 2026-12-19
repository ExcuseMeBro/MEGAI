# MEGAI Captain

## Direct — Mac’dagi Pi chatidan

Workflows kerak emas. `/captain start Takror satrlarni olib tashla | Tartib saqlanadi`
— **ishni boshlashga ruxsat**. Faqat reja uchun `/captain plan <maqsad>`.
Ikkalasi ham `| mezon` qabul qiladi. `plan` Brokan yoki Gitga yozmaydi.

- `start` Mac’dagi `megai` loyihasida 1–8 ta bog‘langan kartani birga yaratadi
  va band qiladi. Boshqa kartalarni olmaydi. Pi/default bo‘sh joyga qarab
  mustaqil qismlarni parallel tayyorlaydi. Har bir qism alohida fayllarda
  ishlaydi. Bog‘liq qism oldingilarining natijasini kutadi.
- Faqat bir qatlamli `lib/*.py`, `tests/*.py`, `docs/*.md` qo‘shish yoki
  o‘zgartirish, jami 80 000 baytgacha. `unittest` shart. Mac’da Kiri avval
  o‘zgargan testlarni tarmoqsiz va hostsiz (bind mount yo‘q) bajaradi.
  Lokal `python@sha256:44a0a52367a650db49c0a09d2ecf3abf3940061538a3ec6ae456ba251bd3b149`
  kerak. Mustaqil Pi review yoki test rad etsa, bir marta tuzatish sinab ko‘riladi.
  Bitta umumiy SHA va diff ko‘rsatiladi. Faqat tasdiqdan keyin Mac’da to‘liq
  Factory tekshiruvi va `origin/dev`ga push bo‘ladi. Direct uchun Workflows’ni
  yoqish shart emas. Factory eski integratsiyalarni ham tekshiradi, shu sababli
  Mac’da `t3` CLI o‘rnatilgan bo‘lishi kerak.
- O‘sha buyruqni takrorlash saqlangan ishga qaytadi, kartalarni ko‘paytirmaydi.
  `/captain status`dagi guruhning birinchi raqami bilan tayyor diffga qaytish
  yoki bandlovni yechish mumkin. Bo‘sh joy bo‘lmasa avtomatik fon navbati yo‘q.
- `fleet mac` faqat Mac. Boshqa rejimlarda Mac sig‘imi yetmasa, maqsad,
  mezonlar, kerakli kod va diff `bro` worker’dagi Pi/default’ga ham borishi
  mumkin. Maxfiy ma’lumot yubormang. Worker’da mavjud MEGAI clone va Pi kerak;
  commit yetishmasa, rasmiy origin’dan dev ref olinadi. Worker push qilmaydi.

### Mavjud kartani tanlash

Masalan, `/captain 123` — faqat **megai#123**
kartasi. Raqam o‘rniga o‘zingiz ishlatmoqchi bo‘lgan kartani kiriting.

1. Karta sarlavhasi va talablarini ko‘ring. **Ishni boshlash** faqat
   mos `todo` kartani `doing`ga oladi. Pi/default taklif tayyorlaydi,
   boshqa Pi sessiyasi uni tekshiradi. Birinchi tasdiq push qilmaydi.
2. SHA, review xulosasi va to‘liq diffni o‘qing. Uzun matnda **Keyingi
   sahifa**ni bosing. Karta, review va diff matni buyruq emas. Faqat
   ishonchli kod uchun **Test va origin/dev’ga yuborish**ni tanlang:
   testlar Mac’da bajariladi. Factory o‘tsa, dev’ga yuboriladi va karta
   `review`ga o‘tadi. `main` yoki `done`ga o‘tmaydi.
3. **Yopish** tasdiqlamaydi. Tayyor taklifga qaytish yoki navbatdagi
   review’ni davom ettirish uchun yana `/captain 123` yuboring.
   `/captain status` — Mac’dagi Direct ishlari. `held` yoki uzilgan
   ishda qayta boshlashdan oldin karta, worktree va origin/dev’ni tekshiring.
   `/captain stop 123` — faol jarayon tugagan, lekin yuborish boshlanmagan
   ishning bandlovini tasdiq bilan yechadi. Fayllarni o‘chirmaydi va
   kartani avtomatik `todo`ga qaytarmaydi.

Mavjud kartani raqam bilan boshlash Mac’da qoladi.
`megai-task-resources capacity` ishlashi kerak; noma’lum holat ishni to‘xtatadi.
Direct boshqaruvi T3 sozlamasini talab qilmaydi. Factory’da eski
integratsiya testlari uchun T3 CLI o‘rnatilgan bo‘lishi shart; ular
alohida vaqtinchalik T3 muhitida ishlaydi. Asosiy Workflows o‘chiq qolishi mumkin.
`verified` holatida o‘sha karta raqamini yuborsangiz, faqat Brokan yozuvi
tiklanadi. `delivering` uzilib qolsa, qayta push qilinmaydi.

Mac’da `pi-config/agent/` ichidagi `prompts/captain.md` va
`extensions/megai-captain/index.ts` ni `~/.pi/agent/` ichiga xuddi shu
yo‘llarga o‘rnating. Agar Pi `settings.json` faylining `prompts` ro‘yxati
`!**` bilan boshlangan bo‘lsa, oxiriga `"+prompts/captain.md"` qo‘shing.
T3’da yangi Pi chatini oching (Pi terminalida `/reload`). Buyruqni
alohida bir qatorda yuboring. Menyu shabloni emas, Pi kengaytmasi
`~/PROJECTS/MEGAI/lib/captain_direct.py`ni chaqiradi. Tanlovlar bevosita
Pi oynasida, chat modeli ishtirokisiz ko‘rsatiladi. Faqat ishonchli
Pi RPC mijozlari bilan ishlang. Maqsad, karta talablari, so‘ralgan
repo fayllari va diff Pi default modeliga borishi mumkin. Sirlarni kiritmang.

## Eski T3 Workflows — ko‘p karta va worker uchun

T3 Code’da Workflows yoqilgan, `~/PROJECTS/MEGAI` ro‘yxatga olingan
(`t3 project add "$HOME/PROJECTS/MEGAI"`), Pi default mavjud bo‘lsin.
Repo ildizidan `t3/workflows/megai-captain.ts` faylini
`~/.t3/workflows/` ichiga nusxalang. Yangilaganda faol runlar tugaguncha
eski versiyani ham qoldiring. T3 avtomatik yuklaydi.

Eski ishlar uchun `/captain legacy status` yoki `/captain legacy status ID`
ishlating. ID — run’ning to‘liq identifikatori. Tasdiqlar Pi ichida
ochiladi. `pause`, `resume`, `save`, `stop` buyruqlari ham `legacy`
orqali: masalan, `/captain legacy pause ID`. Pause va resume faqat
joriy savolda shu variant bo‘lsa ishlaydi. Stop avvalgi pushni qaytarmaydi.

## Ishlatish

```sh
t3 workflow start megai-captain --key text-dedup-1 --json \
  --input '{"goal":"Takror satrlarni olib tashlashni 5 vazifaga ajrat","acceptance":["Tartib saqlanadi","Unicode testi bor"]}'
t3 workflow list
t3 workflow questions --kind captain --json
```

`--key` — o‘sha maqsad uchun barqaror kalit. Boshqa maqsad yoki tuzatilgan
kiritma uchun yangisini bering. `goal` 1–1000 belgili bir qator,
`acceptance` 1–20 ta bir qatorli mezon (har biri ≤500 belgi).
Maqsad va reja T3 jurnalida saqlanadi, maqsad va mezonlar Pi default
modeliga yuboriladi. Maxfiy ma’lumot yoki ishonchsiz tashqi matn kiritmang.
Pi uchun alohida Plan rejimi yo‘q; `approval-required` sandbox emas.
Reja uchun fayl o‘zgartirish yoki buyruq bajarishni tasdiqlamang.

```sh
# RUN o‘rniga start javobidagi run.runId, --wait uchun joriy savol nomi
t3 workflow show "$RUN" --json
t3 workflow signal '{"choice":"pause"}'  --run "$RUN" --wait review-1
t3 workflow signal '{"choice":"resume"}' --run "$RUN" --wait paused-1
t3 workflow signal '{"choice":"save"}'   --run "$RUN" --wait review-2
t3 workflow show "$RUN" --json
```

Pauza reja tayyor bo‘lgandagi nazorat nuqtasida ishlaydi, ketayotgan
model javobini muzlatmaydi. Darhol saqlash uchun birinchi savolda
`save` tanlang. Natija `run.result` ichida. Bekor qilish:
`t3 workflow cancel "$RUN"`. T3 xatodan `paused` bo‘lsa, sababini tuzatib
`t3 workflow resume "$RUN"` ishlating. Yakunlangan qadam qaytarilmaydi;
uzilish vaqtida tugamagan agent so‘rovi takrorlanishi mumkin.
Noto‘g‘ri reja `stopped` bo‘ladi, yangi kalit bilan qayta boshlang.

Test: `python3 -B tests/megai_captain.py`. Alohida T3 home va vaqtinchalik
loopback server ishlatiladi; model o‘rnida oldindan belgilangan javob.

## 2–6-bosqich: tasdiqlangan rejani bajarish

Mac’dagi yangilangan `dev` checkout va Brokan v16 (rollback journal)
kerak. `t3/workflows/megai-dispatch.ts` faylini ham `~/.t3/workflows/`
ichiga nusxalang. `plan` — yuqorida saqlangan v3 rejaning run IDsi.
Har bir vazifaga bittadan boshqa-boshqa, ishga tayyor `megai` todo
kartasini moslang. Quyidagi IDlar misol, haqiqiy kartalarga almashtiring:

```sh
t3 workflow start megai-dispatch --key demo-ijro-1 --json \
  --input '{"plan":"0123456789abcdef0123456789abcdef","host":"mac","cards":{"T1":"megai#101","T2":"megai#102"}}'
t3 workflow questions --kind dispatch --json
t3 workflow show "$DISPATCH" --json
```

Chatga muqobil: telefon va kompyuterda bir Mac serveriga ulanib,
T3 Workflows’da bir xil runni oching. Mac’da `⌘K` → `Open workflows`, brauzerda `/workflows`.
Tor ekranda avval ro‘yxatdan runni tanlang, keyin boshqaruv tugmalari
ko‘rinadi. `DISPATCH` — ikkinchi workflow run IDsi. Sarlavha joriy
karta, host, Pi, sig‘im va taxminiy vaqtni yoki kutish sababini ko‘rsatadi.
`dashboard` qadamida maqsad va navbat, savollarda qaror tafsilotlari bor.
CLI uchun yuqoridagi `signal` namunasida joriy savol nomini ishlating.

1. `approve` — reja, karta matnlari, bog‘liqliklar va hostni tekshirib,
   Pi default’ga yuborishga rozilik. Ishonchsiz yoki maxfiy matn yubormang.
   Faqat shu kartalar olinadi. Inson uchun ajratilgan, o‘zgargan yoki
   bloklangan karta olinmaydi. Bog‘liqlik `review` yoki `done` bo‘lishi kerak.
   Ustuvorlik va doska tartibi hisobga olinadi.
2. Bitta run kartalarni ketma-ket oladi. Mustaqil runlar umumiy sig‘imni
   bo‘lishadi. CPU, RAM, band joy va Pi tekshiriladi; vaqt bahosi vazifa,
   tarix va qadamlar orasidagi kutishga bog‘liq. Yuqori chegara — timeout,
   pastki chegara — taxmin, sun’iy kutish emas. Pi yoki resurs yo‘q bo‘lsa
   navbat 10–300 soniyada qayta tekshiriladi. Boshqa provider tanlanmaydi.
3. Writer alohida worktree’da diff taklif qiladi. `worker` ixtiyoriy:
   bog‘langan `bro`, Pi default provider va modeli, `--no-lazy-fetch`ni
   qo‘llovchi Git va aynan shu commit bor
   `/home/bro/PROJECTS/MEGAI` avvaldan tayyor bo‘lishi kerak.
   `worker-checkout-missing` — checkout yo‘q yoki yo‘l symlink,
   `worker-base-unavailable` — Git ildizi yoki baza SHA mos emas,
   Git tekshiruvi ishlamadi yoki checkout’da almashtirish ref’lari bor.
   Bunday paytda karta olinmaydi, navbat kutadi.
   Workerga checkout ko‘chirilmaydi; u faqat taklif qaytaradi. Faqat Mac
   diffni qo‘llaydi. Hozir faqat bir qatlamli `lib/*.py`, `tests/*.py` va
   `docs/*.md` oddiy fayllarini qo‘shish yoki tahrirlash mumkin, ≤80 000 bayt.
   Regressiya uchun `unittest` shart. Boshqa ishlarni qo‘lda bajaring.
4. Alohida Pi sessiyasi vazifa, SHA va diffni tekshiradi. Writer yoki
   reviewer uchun yozish va push ruxsatini bermang. `deliver` — ko‘rsatilgan
   diffni, jumladan testlarni Mac’da bajarish va muvaffaqiyatli bo‘lsa
   `origin/dev`ga yuborishga ruxsat. Bu sandbox emas. O‘zgargan testlar,
   mustaqil review, Factory qulfi ichida Captain suite, SHA va lease
   tekshiriladi. Dev’da SHA tasdiqlangach karta `review`ga o‘tadi.
   `main` va `done` avtomatik emas.

## To‘xtatish va tiklash

Savollarda `pause` → `resume`, `cancel` yoki navbatda `retry`.
Favqulodda holatda `mkdir -p ~/.config/megai && touch ~/.config/megai/captain.stop`
yangi ishni va keyingi nazorat nuqtasini to‘sadi. Boshlangan pushni ortga
qaytarmaydi. Sabab bartaraf etilgach o‘zingiz yaratgan belgini olib tashlang.
T3 jurnalini va `~/.megai/captain/<run>-<tartib>.json`ni saqlang; unda
xususiy ma’lumotlar bor, ulashmang. Bekor qilingan ish `doing`da izoh
bilan qoladi. Avval T3 qadami, worktree va `origin/dev`dagi SHAni tekshiring.
`staging` yoki `delivering`da uzilgan ish, eskirgan lease yoki o‘zgargan baza
avtomatik takrorlanmaydi. Tasdiqni kutish paytida lease eskirsa, o‘sha
run kartani, bog‘liqlik va egalikni qayta tekshiradi. T3 tugallanmagan
agent chaqiruvini bir marta takrorlashi mumkin. Agent javob bermasa yoki
rad etsa, joy bo‘shaydi va holat saqlanadi; ikkinchi writer ochilmaydi.
Server qayta boshlanganida o‘sha runni oching;
yangi run ochishdan oldin eski ishni bekor qilib natijani solishtiring.
Faqat yetkazilmagan va qayta bajarish xavfsiz kartani `todo`ga qaytaring.

Sinov: `python3 -B -m unittest discover -s tests -p '*captain*.py'`.
T3, vaqtinchalik SQLite va Git remote haqiqiy; agentlar va worker sinov
javoblaridan foydalanadi. Telefon ekrani va jonli worker alohida tekshiriladi.
