# MEGAI Captain · 1-bosqich

Captain bitta maqsaddan tekshiriladigan vazifalar rejasini tuzadi.
`ready` — boshqa vazifaga bog‘lanmagan IDlar, ijro ruxsati emas.
Captain Brokan kartasi yaratmaydi va rejadagi ishlarni boshlamaydi.

## Mac’da ulash

T3 Code’da Workflows yoqilgan, `~/PROJECTS/MEGAI` ro‘yxatga olingan
(`t3 project add "$HOME/PROJECTS/MEGAI"`), Pi default mavjud bo‘lsin.
Repo ildizidan `t3/workflows/megai-captain.ts` faylini
`~/.t3/workflows/` ichiga nusxalang. Yangilaganda faol runlar tugaguncha
eski versiyani ham qoldiring. T3 avtomatik yuklaydi.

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
