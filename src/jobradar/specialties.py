"""Specific roles and industries under each broad one, for nested profile menus.

A pick is stored in the profile as "<broad>/<specific>" (e.g. "software_it/backend").
Matching still filters on the broad code only (postings are labelled at that level);
each specific pick adds its search terms to the person's keywords, which only move
postings up the list. Terms are matched as whole words in the title and description,
so the main local-language words are included where they differ from English.

code: (name, "term|term|...")
"""

from __future__ import annotations

SUBROLES = {
    "software_it": {
        "backend": ("Backend", "backend|back-end|java|python|golang|node.js|php|.net"),
        "frontend": ("Frontend", "frontend|front-end|react|angular|vue|javascript|typescript"),
        "fullstack": ("Full-stack", "full-stack|fullstack|full stack"),
        "mobile": ("Mobile (iOS / Android)", "ios|android|mobile|swift|kotlin|flutter"),
        "devops": ("DevOps / cloud / SRE", "devops|sre|cloud|kubernetes|aws|azure|platform engineer"),
        "qa": ("QA / testing", "qa|tester|test engineer|quality assurance|testing"),
        "security": ("Security", "security|cybersecurity|soc|penetration"),
        "support": ("IT support / sysadmin", "it support|helpdesk|service desk|system administrator|sysadmin"),
        "embedded": ("Embedded / firmware", "embedded|firmware|c\\+\\+"),
        "gamedev": ("Game development", "game|unity|unreal|gameplay"),
    },
    "data_analytics": {
        "analyst": ("Data / BI analyst", "data analyst|bi analyst|business intelligence|power bi|tableau|sql"),
        "scientist": ("Data scientist / ML", "data scientist|machine learning|ml engineer|ai engineer|deep learning"),
        "engineer": ("Data engineer", "data engineer|etl|spark|airflow|data pipeline"),
        "business": ("Business / product analyst", "business analyst|product analyst|requirements"),
        "quant": ("Quant / risk modelling", "quant|quantitative|risk model|actuar"),
    },
    "engineering": {
        "mechanical": ("Mechanical", "mechanical|maschinenbau|mécanique|meccanico|mecánico"),
        "electrical": ("Electrical / electronics", "electrical|electronics|elektro|électrique|elettrico|eléctrico"),
        "civil": ("Civil / structural", "civil engineer|structural|bauingenieur|génie civil"),
        "chemical": ("Chemical / process", "chemical|process engineer|verfahrenstechnik"),
        "automotive": ("Automotive / aerospace", "automotive|aerospace|vehicle|aircraft"),
        "energy": ("Energy / HVAC", "energy|hvac|renewable|solar|wind"),
        "quality": ("Quality / manufacturing engineer", "quality engineer|manufacturing engineer|process improvement|lean"),
    },
    "construction_trades": {
        "electrician": ("Electrician", "electrician|elektriker|électricien|elettricista|electricista"),
        "plumber": ("Plumber / HVAC fitter", "plumber|installateur|plombier|idraulico|fontanero"),
        "builder": ("Builder / bricklayer / carpenter", "builder|bricklayer|carpenter|joiner|maurer|tischler|charpentier"),
        "welder": ("Welder / metalworker", "welder|schweißer|soudeur|saldatore|soldador"),
        "site": ("Site manager / foreman", "site manager|foreman|bauleiter|chef de chantier"),
        "mechanic": ("Mechanic / technician", "mechanic|technician|mechatroniker|mécanicien|meccanico"),
    },
    "manufacturing_production": {
        "operator": ("Machine operator", "operator|maschinenführer|opérateur|operaio"),
        "assembly": ("Assembly / production worker", "assembly|production worker|produktionsmitarbeiter"),
        "supervisor": ("Production supervisor", "supervisor|shift leader|schichtleiter"),
        "qc": ("Quality control", "quality control|inspector|qualitätskontrolle"),
        "cnc": ("CNC / tooling", "cnc|toolmaker|werkzeugmacher"),
    },
    "logistics_transport": {
        "driver": ("Driver (truck / van / bus)", "driver|fahrer|chauffeur|autista|conductor|lkw|hgv"),
        "warehouse": ("Warehouse", "warehouse|lager|entrepôt|magazzino|almacén|picker"),
        "supply": ("Supply chain / planning", "supply chain|planner|procurement|buyer|einkauf"),
        "freight": ("Freight / shipping / customs", "freight|forwarder|shipping|customs|spedition"),
        "fleet": ("Dispatch / fleet", "dispatcher|fleet|disponent"),
    },
    "sales_bizdev": {
        "b2b": ("B2B / account sales", "account executive|account manager|b2b|key account"),
        "retail": ("Retail / field sales", "sales assistant|field sales|außendienst|commercial terrain"),
        "bizdev": ("Business development", "business development|bdr|sdr|partnerships"),
        "presales": ("Pre-sales / solutions", "pre-sales|presales|solutions engineer|solution consultant"),
        "real_estate": ("Real estate agent", "real estate|estate agent|makler|immobilier"),
    },
    "marketing_comms": {
        "digital": ("Digital / performance", "digital marketing|performance|ppc|sem|paid social"),
        "content": ("Content / copywriting", "content|copywriter|editor|redakteur"),
        "brand": ("Brand / communications", "brand|branding|communications|kommunikation"),
        "social": ("Social media / SMM", "social media|community manager|smm"),
        "seo": ("SEO", "seo|search engine"),
        "pr": ("PR / events", "public relations|pr manager|press|events"),
        "product_marketing": ("Product marketing", "product marketing|go-to-market|gtm"),
    },
    "finance_accounting": {
        "accountant": ("Accountant / bookkeeper", "accountant|bookkeeper|buchhalter|comptable|contabile|contable"),
        "controller": ("Controller / FP&A", "controller|controlling|fp&a|financial planning"),
        "audit": ("Audit", "audit|auditor|wirtschaftsprüfer"),
        "tax": ("Tax", "tax|steuer|fiscal|fiscale"),
        "banking": ("Banking / investment", "investment|banking|portfolio|analyst|trader"),
        "payroll": ("Payroll / credit control", "payroll|credit control|accounts payable|accounts receivable"),
    },
    "hr_admin": {
        "recruiter": ("Recruiter", "recruiter|talent acquisition|recruitment|personalberater"),
        "hr": ("HR generalist / business partner", "hr generalist|hr business partner|human resources|personal"),
        "office": ("Office / admin assistant", "office manager|administrator|admin assistant|receptionist|sekretär"),
        "ea": ("Executive / personal assistant", "executive assistant|personal assistant|assistenz"),
        "translator": ("Translator / interpreter", "translator|interpreter|übersetzer|traducteur|traduttore"),
    },
    "legal_compliance": {
        "lawyer": ("Lawyer / legal counsel", "lawyer|legal counsel|solicitor|rechtsanwalt|avocat|avvocato"),
        "paralegal": ("Paralegal / legal assistant", "paralegal|legal assistant"),
        "compliance": ("Compliance / AML", "compliance|aml|kyc|regulatory"),
        "privacy": ("Data protection", "data protection|privacy|gdpr|dpo"),
    },
    "product_design": {
        "product_manager": ("Product manager / owner", "product manager|product owner"),
        "ux": ("UX / UI design", "ux|ui|user experience|interaction design|product designer"),
        "graphic": ("Graphic / visual design", "graphic designer|visual designer|grafikdesigner|graphiste"),
        "3d_motion": ("3D / motion / animation", "3d|motion|animator|animation|visualization|visualisation|blender|cinema 4d"),
        "industrial": ("Industrial / product design", "industrial design|industriedesign|product design"),
        "interior": ("Interior / architecture", "interior|architect|architekt|architecte|architetto"),
        "fashion": ("Fashion / textile", "fashion|textile|apparel"),
    },
    "management_exec": {
        "project": ("Project / programme manager", "project manager|programme manager|program manager|projektleiter|chef de projet"),
        "operations": ("Operations manager", "operations manager|head of operations|coo"),
        "general": ("General manager / director", "general manager|managing director|geschäftsführer|directeur"),
        "consulting": ("Consulting / strategy", "consultant|strategy|berater"),
        "scrum": ("Scrum master / agile coach", "scrum master|agile coach|delivery manager"),
    },
    "healthcare_care": {
        "doctor": ("Doctor", "doctor|physician|arzt|ärztin|médecin|medico"),
        "nurse": ("Nurse", "nurse|pflege|infirmier|infermiere|enfermero"),
        "carer": ("Carer / care assistant", "carer|care assistant|support worker|altenpfleger|aide-soignant"),
        "pharmacy": ("Pharmacist", "pharmacist|apotheker|pharmacien|farmacista"),
        "dental": ("Dental", "dentist|dental|zahnarzt"),
        "therapy": ("Therapy / psychology", "physiotherapist|therapist|psychologist|psychologe"),
        "lab": ("Lab / radiology technician", "laboratory|lab technician|radiograph"),
    },
    "hospitality_retail": {
        "chef": ("Chef / cook", "chef|cook|koch|cuisinier|cuoco|cocinero"),
        "service": ("Waiter / bar", "waiter|waitress|bartender|barista|kellner|serveur|cameriere|camarero"),
        "hotel": ("Hotel / reception", "hotel|reception|front desk|housekeeping|rezeption"),
        "shop": ("Shop assistant / cashier", "shop assistant|cashier|verkäufer|vendeur|commesso|dependiente"),
        "store_manager": ("Store / restaurant manager", "store manager|restaurant manager|filialleiter"),
        "tourism": ("Travel / tourism", "travel|tourism|tour guide|reiseleiter"),
    },
    "education": {
        "teacher": ("School teacher", "teacher|lehrer|enseignant|insegnante|profesor"),
        "language": ("Language teacher / tutor", "language teacher|tutor|esl|tefl"),
        "early": ("Childcare / nursery", "nursery|childcare|erzieher|kita|au pair|nanny"),
        "trainer": ("Corporate trainer / L&D", "trainer|learning and development|l&d|instructional"),
        "university": ("University lecturer", "lecturer|professor|dozent|maître de conférences"),
    },
    "research": {
        "academic": ("Academic / postdoc / PhD", "postdoc|phd|doctoral|research fellow|researcher"),
        "lab": ("Lab scientist", "scientist|laboratory|lab|wissenschaftler"),
        "rnd": ("Industrial R&D", "r&d|research and development|forschung"),
        "clinical": ("Clinical research", "clinical research|clinical trial|cra"),
    },
    "customer_support": {
        "support": ("Customer support agent", "customer support|customer service|kundenservice|service client"),
        "call_centre": ("Call centre", "call centre|call center|contact center"),
        "success": ("Customer success / account care", "customer success|client success"),
        "technical": ("Technical support", "technical support|tech support|1st level|2nd level"),
    },
    "other": {},
}

SUBINDUSTRIES = {
    "tech_software": {
        "saas": ("SaaS / enterprise software", "saas|b2b software|enterprise software"),
        "fintech": ("Fintech", "fintech|payments"),
        "ecommerce": ("E-commerce / marketplaces", "e-commerce|ecommerce|marketplace"),
        "ai": ("AI / data", "artificial intelligence|machine learning|ai"),
        "games": ("Games", "games|gaming|game studio"),
        "telecom": ("Telecom / hardware", "telecom|semiconductor|hardware"),
    },
    "finance_insurance": {
        "bank": ("Banking", "bank|banking"),
        "insurance": ("Insurance", "insurance|versicherung|assurance|assicurazioni"),
        "asset": ("Asset management / funds", "asset management|fund|hedge fund|private equity"),
        "crypto": ("Crypto", "crypto|blockchain|web3"),
    },
    "professional_services": {
        "consulting": ("Management consulting", "consulting|consultancy|beratung"),
        "law": ("Law firms", "law firm|kanzlei|cabinet d'avocats"),
        "audit": ("Audit / accounting firms", "audit|big four|accounting firm"),
        "recruiting": ("Recruiting / staffing", "recruitment agency|staffing|personaldienstleister"),
    },
    "healthcare_pharma": {
        "hospital": ("Hospitals / clinics", "hospital|clinic|klinik|hôpital|ospedale"),
        "pharma": ("Pharma / biotech", "pharma|pharmaceutical|biotech"),
        "medtech": ("Medical devices", "medical device|medtech|medizintechnik"),
        "care": ("Care homes / home care", "care home|home care|pflegeheim"),
    },
    "manufacturing_industrial": {
        "machinery": ("Machinery / equipment", "machinery|maschinenbau|equipment"),
        "chemicals": ("Chemicals / materials", "chemical|chemie|materials|plastics"),
        "food": ("Food & drink production", "food production|lebensmittel|beverage"),
        "electronics": ("Electronics", "electronics|elektronik"),
        "aerospace": ("Aerospace / defence", "aerospace|aviation|defence|defense"),
    },
    "automotive_mobility": {
        "oem": ("Car makers / suppliers", "automotive|oem|tier 1|zulieferer"),
        "ev": ("Electric vehicles / batteries", "electric vehicle|battery"),
        "mobility": ("Mobility services", "mobility|ride-hailing|car sharing"),
    },
    "energy_utilities": {
        "renewables": ("Renewables", "renewable|solar|wind|photovoltaik"),
        "oil_gas": ("Oil & gas", "oil|gas|petroleum"),
        "utilities": ("Utilities / grid", "utility|grid|water|stadtwerke"),
    },
    "construction_realestate": {
        "construction": ("Construction companies", "construction|bau|btp"),
        "architecture": ("Architecture / engineering firms", "architecture|architectural|planungsbüro"),
        "realestate": ("Real estate / property", "real estate|property|immobilien|immobilier"),
    },
    "retail_consumer": {
        "fashion": ("Fashion / luxury", "fashion|luxury|apparel"),
        "fmcg": ("Consumer goods / FMCG", "fmcg|consumer goods|cpg"),
        "online": ("Online retail", "online retail|e-commerce|onlineshop"),
        "stores": ("Shops / supermarkets", "supermarket|retail store|einzelhandel"),
    },
    "hospitality_travel_food": {
        "hotels": ("Hotels", "hotel|resort"),
        "restaurants": ("Restaurants / catering", "restaurant|catering|gastronomie"),
        "travel": ("Travel / airlines", "travel|airline|tour operator"),
    },
    "logistics_transport": {
        "freight": ("Freight / shipping", "freight|shipping|logistics"),
        "parcel": ("Parcel / courier", "parcel|courier|delivery"),
        "rail_aviation": ("Rail / aviation / ports", "rail|railway|airport|port"),
    },
    "media_marketing": {
        "agency": ("Advertising agencies", "agency|advertising|werbeagentur"),
        "media": ("Media / publishing", "media|publishing|newspaper|verlag"),
        "film": ("Film / TV / music", "film|tv|television|music|production company"),
        "games": ("Games", "games|gaming"),
    },
    "education_research": {
        "schools": ("Schools", "school|schule|école|scuola"),
        "universities": ("Universities / institutes", "university|universität|université|institute"),
        "edtech": ("EdTech / language schools", "edtech|language school|sprachschule"),
    },
    "public_nonprofit": {
        "government": ("Government / public sector", "government|public sector|öffentlicher dienst"),
        "ngo": ("NGOs / charities", "ngo|charity|non-profit|nonprofit"),
        "international": ("International organisations", "united nations|un agency|international organisation|eu institution"),
    },
    "other": {},
}

TREES = {"roles": SUBROLES, "industries": SUBINDUSTRIES}


def name(tree: dict, code: str) -> str:
    """'software_it/backend' -> 'Backend'."""
    broad, _, sub = code.partition("/")
    pair = tree.get(broad, {}).get(sub)
    return pair[0] if pair else code


def terms(codes) -> list[str]:
    """Search terms for a profile's specific picks (roles and industries alike)."""
    out = []
    for code in codes:
        broad, _, sub = code.partition("/")
        for tree in TREES.values():
            entry = tree.get(broad, {}).get(sub)
            if entry:
                out += [t.replace("\\+", "+") for t in entry[1].split("|")]
    return list(dict.fromkeys(out))
