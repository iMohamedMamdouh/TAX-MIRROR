# الأدوات والحسابات المطلوبة

| الغرض | الأداة | ملاحظات |
|---|---|---|
| البناء بالذكاء الاصطناعي | Claude Code (أو Cursor كبديل) | |
| إدارة الكود | GitHub (مستودع خاص) | الرفع على السيرفر بـ `git pull` |
| السيرفر | Hostinger VPS بنظام Ubuntu 24.04 | يُفضّل 8GB RAM على الأقل (نموذج الـ embeddings شغال محلي) |
| الدومين | دومينكم | subdomain زي `taxmirror.yourdomain.com` |
| النموذج اللغوي الأساسي | نموذج مفتوح المصدر قوي في العربي (عائلة Qwen أو Llama مثلًا) عبر API متوافق مع OpenAI | دلوقتي من مزوّد استضافة، وبعد التأهل من بيئة المنظمين (LLM as a service)، وفي الإنتاج على سيرفر حكومي |
| النموذج البديل | Claude API | للمقارنة أو الطوارئ فقط، من خلال نفس طبقة التجريد (`app/llm/`) |
| تحويل الصوت لنص | Whisper (مفتوح المصدر) عبر API في الديمو، وfaster-whisper محلي في الإنتاج | الصوت الخام مش بيطلع بره في الإنتاج. للعامية المصرية استخدم `medium` أو أكبر محليًا، أو `whisper-large-v3` عبر Groq |
| قراءة مدة الصوت وفكّه | ffmpeg / ffprobe | محلي، في صورة Docker |
| قراءة الإجابة بصوت (اختياري) | محرك TTS عربي | للشمول وكبار السن |
| الـ Embeddings | BAAI/bge-m3 محلي | بيدعم العربي ومجاني |
| OCR | Tesseract (عربي + إنجليزي) + OpenCV | محلي |
| استخراج نص الـ PDF | Poppler (`pdftotext` و`pdftoppm`) | بيحافظ على ترتيب الأرقام العربية. PyMuPDF كان بيقلبها (2025 → 5202)، ورخصته AGPL |
| قاعدة البيانات | PostgreSQL 16 + pgvector | |
| الـ Backend | Python 3.12 + FastAPI | |
| الـ Frontend | React + TypeScript + Vite + Tailwind | واجهة RTL |
| HTTPS والـ Reverse Proxy | Caddy | شهادة SSL تلقائية |
| التشغيل | Docker + Docker Compose | |
| توليد PDF | WeasyPrint + خط Noto Naskh Arabic أو Cairo | |
| المراقبة | Sentry للأخطاء + UptimeRobot | |
| اختبار الضغط | Locust أو k6 | |

**ملحوظة الخصوصية (للعرض):** النص بيروح للنموذج اللغوي بعد الإخفاء دايمًا. والنظام مصمم يشتغل بالكامل
بنماذج مفتوحة المصدر داخل بيئة حكومية، من غير ما أي بيانات تطلع بره.
