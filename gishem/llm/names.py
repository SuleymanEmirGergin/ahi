"""Given-name dictionary for redact(): no model, no NER.

Source: hand-compiled from the most frequent given names in public statistics (TUIK birth-name
rankings for Turkish names, US SSA popular-name rankings for English ones), plus common
nicknames. Not exhaustive. Every entry is stored already folded (lower-case ASCII skeleton, the
same as roles.fold); this module imports nothing from gishem.llm, because redact is imported
while the llm package is still loading.
"""
# ruff: noqa: SIM905

_ASCII = str.maketrans("şçğöüıâîû", "scgouiaiu")


def fold_name(s: str) -> str:
    return s.replace("İ", "i").replace("I", "i").lower().translate(_ASCII)


# Names that are also ordinary words or places ("deniz", "umut", "can", "ben"): masked only
# after a title ("Deniz Bey", "Sayın Kaya"), never on their own.
AMBIGUOUS_NAMES: frozenset[str] = frozenset(
    """
ada adam alan alev alp amber aral art aslan ates austin ay aydin aziz bahar baris bayram ben
berk bilge bill bulut cagla can carol cennet ceren cesur ceylan charlotte chase chris cicek
cihan cinar cuma daisy damla dawn dean defne demet deniz derya dilek doga dogan don doruk
dost ece ege ekim ekin ela elmas emin engin erdem esen evren eylem eylul faith fatih fidan
filiz firat frank gene gizem gokce gonca grace grant gul gunes guven guy guzel hande hayat
heather hikmet hilal holly hope hunter hurriyet ilgin inci ipek iris irmak ivy jack jasmine
jordan joy june kader kasim kaya kerem koray kudret kutlu lale leo mark mary mason max may
medine mehtap melek meral mert mine mutlu nadir naz nazim nazli nehir nese nihal nilufer
nisan nur onur oya ozan ozgur page pat pearl pelin pinar polat poyraz ramazan ray recep
reyhan rich rob rod rose ruby ruzgar saadet saban sabri sadik sahin savas seher sel sema
serap sevda sevgi sevinc su sue sultan summer sunny tan terry timur tolga toprak tuna ufuk
ugur umit umur umut veli victoria violet will yagmur yaren yasemin yigit yildiz yuksel
""".split()
)

GIVEN_NAMES: frozenset[str] = frozenset(
    """
aaron abdullah abdurrahman abigail ada adam adnan ahmet alaattin alan albert alev alex
alexander ali alice alp alper amanda amber amelia amy andrea andrew andy angela anna anthony
aral arda arif art arthur arzu ashley aslan asli asuman ates atilla austin ay ayca aydin
ayhan aylin aynur ayse aysegul aysel aysun ayten aziz bahadir bahar bahriye barbara baris
batuhan bayram ben benjamin beren berk berkay berna berrin beth betty betul beyza bilal
bilge bill billy birol birsen bora brandon brenda brian bruce bryan bulent bulut bunyamin
burak burcu burhan buse busra cafer cagla caglar cagri can canan cansu carl carol carolyn
catherine celal cem cemile cengiz cennet ceren cesur ceyda ceylan charles charlotte chase
cheryl chloe chris christian christina christine christopher cicek cigdem cihan cinar colin
coskun cuma cuneyt cynthia daisy damla dan daniel dave david davut dawn dean deborah debra
defne demet deniz dennis derya diane dilan dilara dilek doga dogan don donald donna dorothy
doruk dost douglas dudu dursun duygu dylan ebru ece ed eda edward efe ege egemen ekim ekin
ekrem ela elcin eleanor elif elizabeth ella elmas elvan emel emily emin emine emma emrah
emre emriye enes engin ensar eray ercan erdem eren erhan eric erkan erol ersin ertugrul esen
esma esra ethan eugene evren eylem eylul ezgi fadime fahri faith faruk fatih fatma fehime
ferhat feride ferit fidan figen fikret filiz firat frank fred fuat fulya funda furkan galip
gamze gareth gary gene george giray gizem gloria gokay gokce gokhan gonca grace graham grant
gregory gul gulay gulcin guler gulizar gulnur gulsen gulsum gulten gunes guray gurhan gurkan
gursel guven guy guzel hacer hakan hakki halil halit haluk hamza handan hande hanife hannah
harold harry harun hasan hatice havva hayat hayri hayriye heather helen henry hidayet hikmet
hilal hilmi holly hope hulya humeyra hunter hurriyet huseyin husnu ian ibrahim iclal idris
ihsan ikbal ilayda ilgin ilhan ilker ilknur ilyas inci ipek irem iris irmak isa isabella
ismail ivy jack jacob jacqueline jale james jane janet janice jasmine jason jeffrey jen
jennifer jenny jeremy jerry jesse jessica jim joe john johnny jonathan jordan joseph joshua
joy joyce julia julie june justin kaan kader kadir kadriye kamile karen kasim kate katherine
kathleen katie kaya kazim kelly kemal kenan kenneth kerem kevin kevser kezban kimberly koray
kubilay kubra kudret kursad kursat kutay kutlu kyle lale lamia lara larry latife laura
lauren lawrence leman leo levent leyla liam lily linda lisa liz logan louis lucas lucy luke
lutfi lutfiye madison mahir mahmut margaret maria marie mark martha mary mason matt matthew
max may mazlum medine megan mehmet mehtap melahat melek melih melike melissa menderes meral
mert merve meryem mesut metehan metin mevlut mia michael michelle mike mine mira mirza
muammer mucahit muge muhammed muharrem mujde munevver murat mustafa mutlu muzaffer nadir
nalan nancy nathan naz nazan nazif nazim nazli nebahat necati necip necla nedim nehir neil
nejat nermin nese neslihan nesrin nevin nevzat nezihe nicholas nick nicole nigel nihal nihat
nilay nilufer nisan niyazi noah nur nuran nuray nurcan nurettin nurgul nuri oguz oguzhan
okan oksan oktay oliver olivia omer onder onur orcun orhan orkun oscar osman oya oyku ozan
ozcan ozden ozge ozgur ozlem page pamela pat patricia patrick paul pearl pelin perihan peter
philip pinar polat poyraz rabia rachel ralph ramazan rasim rauf ray raymond rebecca recep
refik remzi resat reyhan rich richard rifat riza rob robert rod ronald rose roy ruby ruhsar
rukiye russell rustu ruth ruzgar ryan saadet saban sabiha sabri sadik sahika sahin sait
sakine salih sally sam samantha samet sami samuel sandra sara sarah savas scott sean sebnem
seda sedat seher sel selami selcuk selim selin selma sema semih semra sena serap sercan
serdar serife serkan serpil sertan servet sevda sevgi sevil sevim sevinc sevtap seyda seyma
sezen sezer sezgin sharon shirley sibel simon sinan sinem sitki soner songul sophia
stephanie stephen steve steven stuart su sue sukran sukru sule suleyman sultan sumeyye
summer sunny susan tahir tahsin talat tamer tan taner tanju tansel tarik tayfun taylan
teresa terry tevfik thomas tim timothy timur tolga tom tony toprak trevor tuba tugba tugrul
tulay tulin tuna tunc tuncay tuncer turan turgut tyler ufuk ugur ulas ulku umit umur umut
utku vahit vedat veli victoria violet virginia volkan vural walter wayne will william willie
yagiz yagmur yahya yakup yalcin yaren yasar yasemin yasin yavuz yeliz yigit yildiz yucel
yuksel yunus yusuf zachary zafer zehra zekeriya zeki zeliha zerrin zeynep zihni zubeyde
zuhal
""".split()
)


# Common surnames (TUIK and census style lists). A capitalised ambiguous given name followed by
# one of these is a full name ("Chris Smith"). Surnames that are also ordinary words, places or
# show names (park, hall, kule, king, yildiz, bulut, aydin, konak, karagoz, brown, cooper) are
# left out on purpose: they would eat booking text ("Ay Yıldız Tiyatrosu").
SURNAMES: frozenset[str] = frozenset(
    """
acar acikgoz adams akbulut akgul aksoy akturk allen anderson andrews armstrong aydogan aydogdu
babacan bailey barnes basaran baysal bektas bennett bilgin bilir boyd bozkaya bozkir bozkurt
bradley caglar cakir campbell carroll cetin cetinkaya chavez chen clark coleman collins coskun
cox crawford cruz cunningham dalgic daniels davis demirci demirel dinc dixon duncan dursun
edwards ekici ekinci elliott ellis erdogan eren erkan eroglu erol ersoy evans ferguson foster
franklin garcia gedik gencer gibson gokce gokmen gomez gonzalez gordon graham greene griffin
gulec guler gunduz gungor gurbuz hacioglu hamilton harris harrison hawkins hayes henderson
hernandez hicks howard hughes inan jackson jenkins johnson jones kacar kandemir karabulut
karaca karakaya karatas kaya kelley kelly kennedy khan kilinc kim kocabas kocak kocaman koksal
korkmaz lawrence lawson lee lewis lopez martin martinez matthews mcdonald miller mitchell moore
morgan morris murphy murray myers nelson nguyen nichols okumus olson onal oral ortiz owens
ozbek ozcan ozdemir ozer ozkan ozkaya ozturk ozyurt patel patterson payne pekcan perkins perry
peters peterson phillips polat powell qureshi reynolds richardson riley roberts robertson
robinson rodriguez rogers ross ruiz russell sanders saygin scott sener sezer simmons sims singh
smith snyder sonmez soylu stephens stewart sullivan tasdemir taskin taylor tekin tezcan thomas
thompson tosun tuncer turan turner unal uysal vural wagner wallace warren watkins watson webb
williams willis wilson wong wright yalcin yaman yavuz yazgan yazici yetkin yigit yilmaz
yilmazer yucel yuksel yurdakul
""".split()
)
