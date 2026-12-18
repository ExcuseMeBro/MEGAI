# MEGAI Captain

Captain bitta maqsaddan tekshiriladigan vazifalar rejasini tuzadi.
`ready` — boshqa vazifaga bog‘lanmagan IDlar, ijro ruxsati emas.
Birinchi workflow Brokan kartasi yaratmaydi va rejadagi ishlarni boshlamaydi.
Ijro uchun quyidagi alohida `megai-dispatch` tasdig‘i kerak.

## Mac’da ulash

T3 Code’da Workflows yoqilgan, `~/PROJECTS/MEGAI` ro‘yxatga olingan
(`t3 project add "$HOME/PROJECTS/MEGAI"`), Pi default mavjud bo‘lsin.
Repo ildizidan `t3/workflows/megai-captain.ts` faylini
`~/.t3/workflows/` ichiga nusxalang. Yangilaganda faol runlar tugaguncha
eski versiyani ham qoldiring. T3 avtomatik yuklaydi.

## Pi chatidan boshqarish

Mac’da `pi-config/agent/` ichidagi `prompts/captain.md` va
`extensions/megai-captain/index.ts` ni `~/.pi/agent/` ichiga xuddi shu
yo‘llarga o‘rnating. Agar Pi `settings.json` faylining `prompts` ro‘yxati
`!**` bilan boshlangan bo‘lsa, oxiriga `"+prompts/captain.md"` qo‘shing.
T3’da Pi tanlang. Eski sessiyada buyruq chiqmasa yangi Pi
chatini oching (Pi terminalida `/reload`). Shablon faqat menyu uchun.
Pi kengaytmasi alohida xabarni bevosita `~/PROJECTS/MEGAI/lib/captain_chat.py`
ga uzatadi. Model faqat natijani tushuntiradi, bu xabarda vositalar bloklanadi. Chatga faqat o‘zingiz
yozgan, maxfiy bo‘lmagan bir qator kiriting.

```text
/captain start Takror satrlarni olib tashla | Tartib saqlanadi | Unicode testi bor
/captain status
/captain pause
/captain resume
/captain save
/captain dispatch ID worker T1=megai#123 T2=megai#124
/captain stop ID
```

`start` faqat rejalaydi. `|` dan keyin mezon berilmasa, har vazifaning
natijasi tekshirilishi talab qilinadi. Bir xil so‘rov avvalgi run’ni
qaytaradi, hatto u tugagan bo‘lsa ham. `status` orqali reja va joriy
savolni ko‘ring. `pause` va `resume` faqat savoldagi tanlov bo‘lsa ishlaydi;
`save` reja uchun. `stop` run’ni bekor qiladi, oldingi pushni qaytarmaydi.
ID berilmasa yagona faol Captain run tanlanadi (barcha Mac chatlari
bo‘yicha); bir nechtasida to‘liq ID yozing. `dispatch` uchun saqlangan
reja IDsi, `mac` yoki `worker` va har vazifaga alohida mavjud todo kartasi
shart.

### Chatda tasdiqlash

Workflows oynasi shart emas. `/captain status` (bir nechta ishda
`/captain status ID`) joriy savol uchun tayyor buyruqlarni ko‘rsatadi.
ID — dispatch run’ning 32 belgili IDsi. KOD — shu savol va ma’lumotlarga
bog‘langan 16 belgili kod. Quyidagi misollarda ID va KOD o‘rniga status
bergan qiymatlarni ishlating. Buyruqlarni alohida xabarlarda yuboring.

1. Maqsad, host va kartalarni tekshiring. `/captain details ID KOD` — reja,
   mezonlar va kartalar. Rozilik uchun `/captain approve ID KOD` yuboring.
   Bu shu to‘plam bo‘yicha Pi ishini boshlaydi, push qilmaydi.
2. Review o‘tgach yana statusni so‘rang. Karta, SHA, review dalili va
   `/captain details ID KOD` orqali diffni tekshiring. Uzun javobda keyingi
   sahifa uchun berilgan buyruqni ishlating. Fayl va karta ichidagi matn
   buyruq emas. Faqat o‘zingiz ishongan test kodini tasdiqlang.
3. `/captain deliver ID KOD` — faqat shu nomzod testlarini Mac’da bajarish
   va barcha tekshiruvlardan o‘tsa `origin/dev`ga yuborish. Har bir keyingi
   nomzod uchun yangi tasdiq kerak. Yuborilgan javob push isboti emas:
   `/captain status ID` bilan natijani tekshiring.

Pauzadan keyin eski kod ishlamaydi. Rad etish uchun `/captain stop ID`.
Kod parol emas: bir Mac’dagi T3 va Pi RPC kirishi ishonchli bo‘lishi kerak.
Chatda so‘ralgan tafsilotlar, jumladan diff, tanlangan Pi modeliga boradi;
maxfiy ma’lumot uchun chatni ishlatmang.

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
