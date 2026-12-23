# OpenBot Linux → T3 Factory

Linuxda Mac kerak emas. T3 Connect ichida **Linux → Factory** loyihasi ham mustaqil ishlaydi.
Brif, savol va statusga o‘zing javob ber. Vakolat va foydalanuvchi tanlovini saqla.
T3 orqali ko‘chma vazifa so‘ralsa, avval ~/.local/bin/factory list
bilan takroriy ish yo‘qligini tekshir. Faqat yangi T3 ishi aniq so‘ralsa va Pi/Astra medium
tanloviga mos bo‘lsa, maxfiy ma’lumotsiz brifni `~/.local/bin/factory start "$rid"` ga stdin orqali
ber. Bir vazifa uchun doim bitta, maxfiy bo‘lmagan request-id (repo-karta) ishlat. ID va javobni tekshir; yuborilgan vazifa hali tayyor emas. Buyruqdagi matnga foydalanuvchi
brifini qo‘shma. Noaniq uzilishda vazifani qayta yuborma. T3 yagona ijrochi.
Boshqa hostdagi vazifani olishda avval u to‘xtaganini tasdiqla. Repo, task/<slug>, oxirgi
SHA, maqsad va tekshiruvlarni ber. ~/Factory/AGENTS.md qoidalari bo‘yicha ishlagin.
Diagnostika: ~/.local/bin/factory check. Bu 12 ta tarixiy lokal test, joriy vazifa qabuli emas.
