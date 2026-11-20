# Coordinator: ikki qurilmali Tailscale piloti

Pilot faqat operator boshlaganda ishlaydi. Coordinator avval sinov workerini
(canary), keyin qolganlarini chegaralangan to‘lqinlarda yangilaydi. Birinchi
xatoda keyingi workerlar rejalashtirilmaydi. Tarmoq orqali faqat holatni o‘qish
va imzolangan relizni qo‘llash, tasdiqlash yoki bekor qilish mumkin. Shell,
SSH, masofaviy buyruq, paket URL’i, avtomatik o‘rnatish va rejali ishlar yo‘q.

## Rollar va platforma

- **Windows 11 markazi:** Windows’dagi OpenBot operator muloqoti uchun ishlatilishi
  mumkin. Bu repodagi Coordinator CLI, worker va Brokan qabul darvozasi native
  Windows’da qo‘llanmagan. OpenBot’ning Windows’da ishlashi uning ichidan bu
  pilotni bevosita ishga tushirish mumkinligini anglatmaydi; integratsiya avtomatik emas.
- **POSIX Coordinator va worker:** nomzod fayl qulfi va atomik jurnal uchun
  POSIX API’laridan foydalanadi. Lokal macOS tekshiruvi real ikki-host qabulining
  o‘rnini bosmaydi. Linux, Linux VM yoki WSL2 tanlansa, Tailscale identifikatsiyasi,
  socket bind, fayl qulfi va Pi aynan o‘sha muhitda alohida sinovdan o‘tishi kerak.
  Windows va WSL’da bir vaqtda Tailscale yoqish, `0.0.0.0` ga bind qilish yoki
  internetga port ochish tavsiya qilinmaydi. [Oldingi sintetik pilot](coordinator-rollout.md)
  bundan mustaqil va u ham native Windows uchun emas.

## Oldindan tayyorlash

1. Operator Coordinator va **ikkita alohida tasdiqlangan worker** OS/rolini
   aniqlaydi. Har biri uchun o‘sha qurilmada `tailscale status --json` dagi
   barqaror `ID` va `100.64.0.0/10` ichidagi IPv4 manzilni tekshiradi.
   Lookup faqat mahalliy Tailscale mijozidan; DNS yoki tarmoqdan yuborilgan
   identifikatsiya yozuvi ishonch manbasi emas. Kerakli kirish siyosati avvaldan
   mavjud bo‘lishi lozim: faqat ushbu Coordinator’dan ushbu workerlarga pilot
   porti. Kod Tailscale kirish qoidalarini o‘zgartirmaydi.
2. Har workerda alohida oddiy **non-root** OS foydalanuvchisi, uning xususiy
   ish papkasi va tasdiqlangan Python 3.11+ (TLS 1.3), OpenSSL 3+, Node 22.19+
   hamda Tailscale kerak. Ish papkasi mavjud Pi/OpenBot profili yoki Git loyiha
   ichida bo‘lmasin; boshqa foydalanuvchi yozishi mumkin bo‘lgan ACL bo‘lmasin.
   Bir xil ko‘rib chiqilgan candidate checkout to‘plamini har uch tomonda
   out-of-band yetkazing va `build` chiqishini solishtiring. Worker boshqa
   build’dan kelgan amallarni diskka yozishdan oldin rad etadi. Hech bir ishlab
   turgan agent auth, sessiya, provider, model, thinking yoki tasklariga tegmang.
3. TLS uchun faqat pilotga tegishli CA, har qurilmaga noyob sertifikat va kalit
   hamda alohida Ed25519 reliz imzolash kaliti tayyorlang. Sertifikat pinini
   haqiqiy qurilmadan xavfsiz kanal orqali tasdiqlang:
   `openssl x509 -in cert.pem -outform DER | openssl dgst -sha256`.
   Qurilmalar CA va faqat ochiq reliz kalitini (`openssl pkey -in release.key -pubout -outform DER -out release-pub.der`)
   oladi. TLS kalit faqat o‘z qurilmasida, reliz maxfiy kaliti esa faqat alohida
   imzolovchida qoladi. Maxfiy kalit fayllari `0600`. Server va mijoz ikkisi ham
   CA, aniq sertifikat SHA-256 va Tailscale peer mosligini tekshiradi. Sertifikat
   yoki ro‘yxat o‘zgarsa, tugallanmagan rolloutni hal qilmasdan qayta ro‘yxatdan o‘tmang.
4. Workerga har platformaga mos, alohida ishonchli manbadan olingan offline Pi
   runtime nusxasini oldindan yetkazing. Nomzod `@earendil-works/pi-coding-agent`
   1.5.2 `node_modules` joylashuvidan foydalanadi; boshlang‘ich fayl
   `node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js`. Faqat ko‘rib
   chiqilgan runtime va bog‘liqliklar; auth/config yoki `node_modules/.bin`
   symlinklarini ko‘chirmang. `runtime-digest` barcha oddiy fayllarni hisoblaydi;
   mutatsiya va linklarni qabul qilmaydi. Chiqish bo‘yicha nusxani
   `<root>/runtimes/<sha256>` ga joylang va digesti `approved_runtimes`ga kiriting.
   Rollout shu oldindan provision qilingan real Pi runtime’ni tanlaydi; uning
   executable baytlari hech qachon tarmoq buyrug‘idan o‘rnatilmaydi. Keyingi Pi
   versiyasi uchun alohida tasdiqlangan runtime nusxasi va yangi reliz kerak.

## Operator amallari

Quyidagi buyruqlar POSIX checkout ildizida bajariladi. `PILOT_PARENT` mavjud,
kanonik absolyut va `0700` papka; `init` bergan aniq `root` mos JSON’ga kiritiladi.
Haqiqiy IP, node ID yoki kalitlarni namunalarga, Git’ga yoki chatga yozmang.

```sh
python3 -I -B lib/coordinator_tailnet.py build
python3 -I -B lib/coordinator_tailnet.py init --parent "$PILOT_PARENT"
python3 -I -B lib/coordinator_tailnet.py runtime-digest --runtime "$RUNTIME_COPY"
```

Namuna: [Coordinator](examples/coordinator-tailnet-coordinator.json),
[worker](examples/coordinator-tailnet-worker.json), [reliz manifesti](examples/coordinator-tailnet-release.json).
Har workerda o‘z configi bo‘ladi. `openssl`, `tailscale` va `node` — operator
tekshirgan mahalliy executable’larning absolyut yo‘llari; konfiguratsiya va sertifikat
fayllari ham absolyut, symlinksiz va boshqa foydalanuvchi tomonidan yozilmaydigan
bo‘lsin. `schema: 1`, fleet va worker ID’lari ikki tomonda mos kelishi lozim.
Coordinator ishchi bo‘lmagan qurilma; portni faqat worker aniq Tailscale IP’da tinglaydi.
Alohida ish oynasida operator ikki worker listenerini muddatli foreground rejimda
boshlaydi (ishga avtomatik qo‘shmang):

```sh
python3 -I -B lib/coordinator_tailnet.py serve --config "$WORKER_CONFIG" --seconds 600
```

Reliz raqamlari o‘suvchi butun son. Manifest barcha tasdiqlangan workerlar va
ularning digestlarini birga imzolaydi. `label` bilan Pi skill/plagin nomi
versiyalanadi; ular o‘zgarmas, zararsiz pilot shablonlari. Boshqariladigan Pi
sozlamasi `enableSkillCommands: true`; payload arbitrary TS, settings, provider
kaliti yoki session qabul qilmaydi. `sign` mahalliy faylni o‘qiydi va JSON chiqaradi:

```sh
umask 077
python3 -I -B lib/coordinator_tailnet.py sign --config "$COORDINATOR_CONFIG" \
  --manifest "$MANIFEST" --signing-key "$SIGNING_KEY" > "$SIGNED_BUNDLE"
python3 -I -B lib/coordinator_tailnet.py status --config "$COORDINATOR_CONFIG"
python3 -I -B lib/coordinator_tailnet.py rollout --config "$COORDINATOR_CONFIG" --bundle "$SIGNED_BUNDLE"
```

`status` har workerning reliz digesti, transaksiyasi va to‘rtta komponent holatini
ko‘rsatadi. Pi haqiqiy CLI va RPC orqali offline ishga tushadi; yuklangan skill va
plagin, Pi versiyasi va Pi’ning o‘z settings reader’i sinaladi. Model so‘rovi yoki
login yo‘q. Workerda `probe --config "$WORKER_CONFIG"` ham shu tekshiruvni yakka
ishlatadi. Probe lease turganda yangilanish `busy` bilan qaytadi; ishni to‘xtatmaydi.
Pilot haqiqiy Brokan task yoki oddiy Pi sessiyasini boshqarmaydi.

`needs-recovery` bo‘lsa jurnallarni tahrirlamang, yangi rollout boshlamang.
Faqat avvalgi config va endpointlar bilan `recover --config "$COORDINATOR_CONFIG"`
ishlating; u yozilgan qarorni takrorlaydi. Xato canary worker o‘z atomik
ko‘rsatkichini avvalgi profilga qaytaradi; followerga apply yuborilmaydi. Uzilgan
peer qaytmaguncha rollback/commit tasdiqlanmagan deb turing. Rollback’da avvalgi
profile fayllari tekshiriladi; `probe` bilan ularni qayta ishga tushirib tekshiring.
Jarayon terminal yopilganda yoki muddat tugaganda to‘xtaydi. Profil fayllari va
jurnal mahalliy qoladi; diskdan avtomatik tozalanmaydi (har pilotda ko‘pi bilan
256 Coordinator relizi, alohida pilot ildizi va disk kvotasi tavsiya qilinadi).

## Ikki qurilmali qabul — majburiy

1. Ikki workerning OS’i va ID/IP/sertifikat pinlarining tasdiqlanishi, mos
   runtime’lari va disposable profillari tekshiriladi. Har uch tomondagi `build`
   mos bo‘lishi kerak. Operator tegishli tashqi trafik cheklovini va oddiy Pi
   profiliga kirish yo‘qligini alohida user/OS siyosati bilan tekshiradi. Auth yoki
   sessiyaning mazmunini dalil fayliga ko‘chirmang. Lokal qurilma yoki ping yetarli emas.
2. Tasdiqlangan ikki ID, config va ikki imzolangan reliz yo‘llarini shaxsiy
   `0600` live-input JSON’iga kiriting. Maydonlari: `schema` (1), `approved_build`
   (`build` SHA-256), `approved_nodes` (`{"worker-id":"StableID"}`), `config`,
   `good`, `bad` (absolyut fayl yo‘llari). Birinchi reliz real Pi versiyasiga mos;
   ikkinchisi keyingi raqam va o‘sha runtime digestlari bilan ataylab `0.0.0`
   Pi versiyasini kutadi. Bu boshqariladigan canary health xatosi; alohida
   arbitrary fail yoki shell amali yo‘q. Mavjud pending bo‘lsa avval hal qiling.
3. Operator va task egasi birga frozen schema-4 command’ni ishga tushiradi.
   Tekshiruv real ikki workerda sog‘lom holat, canary → follower, keyingi canary
   xatosida **aynan avvalgi digest**ga qaytish va follower o‘zgarmaganini solishtiradi.
   Hujjat yoki lokal laboratoriya natijasi PASS emas; bu o‘tmaguncha push/review yo‘q.
