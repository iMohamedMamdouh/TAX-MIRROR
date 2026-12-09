export type Lang = 'ar' | 'en'

type StringKeys =
  | 'brand' | 'tagline' | 'welcomeTitle' | 'welcomeBody' | 'noPii' | 'notOfficial' | 'placeholder'
  | 'send' | 'comingSoon' | 'backend' | 'ok' | 'down' | 'langToggle' | 'disclaimer'

export type Strings = Record<StringKeys, string>

export const strings: Record<Lang, Strings> = {
  ar: {
    brand: 'مرآة الضرائب الذكية',
    tagline: 'اسأل بلغتك. اعرف حقك. الحق ميعادك.',
    welcomeTitle: 'أهلًا بك',
    welcomeBody:
      'أنا مساعد استرشادي مستقل يساعدك على فهم التيسيرات الضريبية التي قد تنطبق عليك، وشروطها ومستنداتها ومواعيدها.',
    noPii: 'لا أحتاج أي بيانات شخصية: لا رقم قومي، ولا رقم تسجيل ضريبي، ولا اسم، ولا هاتف.',
    notOfficial: 'هذه الأداة ليست تابعة لمصلحة الضرائب أو وزارة المالية.',
    placeholder: 'اكتب سؤالك هنا… مثال: عندي ورشة نجارة، فيه تسهيلات ليا؟',
    send: 'إرسال',
    comingSoon: 'المحادثة قيد البناء (المرحلة 5 و7). المحرك ودرع الخصوصية يعملان على الخادم.',
    backend: 'حالة الخادم',
    ok: 'متصل',
    down: 'غير متصل',
    langToggle: 'English',
    disclaimer: 'هذه إجابة استرشادية ولا تُعد رأيًا ملزمًا لمصلحة الضرائب أو فتوى ضريبية.',
  },
  en: {
    brand: 'TAX MIRROR',
    tagline: 'Ask in your language. Know your rights. Meet your deadline.',
    welcomeTitle: 'Welcome',
    welcomeBody:
      'I am an independent advisory assistant that helps you understand tax facilitations that may apply to you, their conditions, documents and deadlines.',
    noPii: 'I do not need any personal data: no national ID, tax registration number, name, or phone.',
    notOfficial: 'This tool is not affiliated with the Egyptian Tax Authority or the Ministry of Finance.',
    placeholder: 'Type your question… e.g. I run a small workshop, are there any facilitations for me?',
    send: 'Send',
    comingSoon: 'Chat is under construction (phases 5 & 7). The rules engine and privacy shield run on the server.',
    backend: 'Server status',
    ok: 'connected',
    down: 'offline',
    langToggle: 'العربية',
    disclaimer: 'This answer is for guidance only and is not a binding opinion of the Tax Authority or a tax ruling.',
  },
}
