"""Flexible product and channel taxonomy for Iran's domestic wholesale market.

Product identity, seller channel, customer segment and operating risk are
separate axes. A product may be sold through multiple channels.
"""

MARKET_CHANNELS = {
    "food_distribution_core": {
        "label_fa": "پخش عمده مواد غذایی",
        "products": ["rice", "vegetable_oil", "tomato_paste", "sugar", "qand", "tea",
                     "rock_candy", "chickpeas", "beans", "pasta", "sauces",
                     "soft_drinks", "canned_food", "canned_tuna", "eggs",
                     "lentils", "split_peas", "salt", "biscuits", "wafers",
                     "confectionery", "pickles", "vinegar", "honey", "coffee"],
        "customers": ["restaurants", "supermarkets", "sandwich_shops",
                      "coffeehouses", "high_footfall_retail"],
    },
    "household_cleaning": {
        "label_fa": "شوینده و بهداشتی خانگی",
        "products": ["laundry_detergent", "soap", "bleach", "dishwashing_liquid",
                     "fabric_softener", "household_cleaners"],
        "customers": ["supermarkets", "grocery_stores", "high_footfall_retail"],
    },
    "personal_care_cosmetics": {
        "label_fa": "لوازم آرایشی و بهداشتی شخصی",
        "products": [],  # kept separate; product list will be populated from market evidence
        "customers": ["cosmetics_shops", "supermarkets", "pharmacies", "high_footfall_retail"],
    },
    "baby_and_feminine_care": {
        "label_fa": "پوشک و بهداشت بانوان",
        "products": ["baby_diapers", "sanitary_pads"],
        "customers": ["supermarkets", "grocery_stores", "pharmacies",
                      "high_footfall_retail"],
    },
    "meat_poultry": {
        "label_fa": "گوشت و مرغ",
        "products": ["meat", "poultry"],
        "customers": ["butchers", "poultry_shops", "supermarkets", "restaurants"],
    },
    "processed_meat": {
        "label_fa": "سوسیس و کالباس",
        "products": ["sausages", "cold_cuts"],
        "customers": ["processed_meat_shops", "supermarkets", "sandwich_shops"],
    },
    "dairy": {
        "label_fa": "لبنیات",
        "products": ["dairy", "milk", "yogurt", "cheese", "butter"],
        "customers": ["dairy_shops", "supermarkets", "restaurants", "coffeehouses"],
    },
    "herbalist_and_spice": {
        "label_fa": "عطاری، ادویه و نشاسته",
        "products": ["spices", "saffron", "starch"],
        "customers": ["herbalists", "spice_wholesalers", "high_footfall_retail"],
    },
    "nuts_dried_fruit": {
        "label_fa": "خشکبار، آجیل و میوه خشک",
        "products": ["nuts", "dried_fruits", "dates", "raisins"],
        "customers": ["nuts_and_dried_fruit_shops", "confectionery_shops",
                      "supermarkets", "high_footfall_retail"],
    },
    "jam_and_preserves": {
        "label_fa": "مربا و فرآورده‌های نگهداری‌شده",
        "products": ["jam"],
        "customers": ["food_distribution", "supermarkets", "grocery_stores"],
        "operating_note": "expiry_date_and_shelf_life_review",
    },
    "fresh_produce": {
        "label_fa": "میوه و تره‌بار تازه",
        "products": ["fresh_fruit", "fresh_vegetables"],
        "customers": ["produce_markets", "greengrocers", "restaurants"],
    },
}

CUSTOMER_SEGMENTS = {
    "restaurants": "رستوران‌ها",
    "supermarkets": "سوپرمارکت‌ها",
    "grocery_stores": "خواربارفروشی‌ها",
    "sandwich_shops": "ساندویچی‌ها",
    "coffeehouses": "قهوه‌خانه‌ها",
    "high_footfall_retail": "فروشگاه‌های دارای پاخور و فروش مستقیم",
    "butchers": "قصابی‌ها و فروشگاه‌های گوشت",
    "poultry_shops": "مرغ‌فروشی‌ها",
    "processed_meat_shops": "فروشگاه‌های سوسیس و کالباس",
    "dairy_shops": "لبنیاتی‌ها",
    "herbalists": "عطاری‌ها",
    "spice_wholesalers": "عمده‌فروشان ادویه",
    "nuts_and_dried_fruit_shops": "خشکبارفروشی‌ها",
    "confectionery_shops": "شیرینی‌فروشی‌ها",
    "pharmacies": "داروخانه‌ها",
    "cosmetics_shops": "فروشگاه‌های آرایشی و بهداشتی",
    "produce_markets": "میادین و عمده‌فروشی تره‌بار",
    "greengrocers": "میوه‌فروشی‌ها",
}

# Search categories are deliberately more granular than channels. This makes
# it possible to measure demand and competition per product without merging
# independent distribution channels.
PRODUCT_CATEGORIES = {
    "sugar": ["شکر", "شکر خام", "شکر سفید", "شکر تصفیه", "شکر برزیلی", "نیشکر", "sugar", "raw sugar", "refined sugar", "white sugar", "cane sugar", "brown sugar", "sucrose", "icumsa", "icumsa 45", "icumsa45", "vhp", "vvhp", "crystal sugar", "açúcar", "acucar", "azúcar", "sucre", "سكر", "السكر", "şeker", "seker", "сахар"],
    "qand": ["قند", "قند شکسته", "قند کله", "قند حبه", "قند عمده", "sugar cubes", "sugar lumps"],
    "rice": ["برنج", "برنج ایرانی", "برنج پاکستانی", "برنج هندی", "rice", "basmati", "paddy"],
    "vegetable_oil": ["روغن خوراکی", "روغن آفتابگردان", "روغن سویا", "روغن پالم", "روغن مایع", "روغن سرخ کردنی", "vegetable oil", "sunflower oil", "soybean oil", "palm oil", "canola oil", "edible oil"],
    "tea": ["چای", "چای سیاه", "چای سبز", "چای خارجی", "چای ایرانی", "tea", "black tea", "green tea", "loose leaf tea", "ctc tea", "orthodox tea", "tea bags"],
    "lentils": ["عدس", "lentil", "lentils"],
    "beans": ["لوبیا", "لوبیا چیتی", "لوبیا قرمز", "لوبیا سفید", "beans", "kidney beans", "pinto beans"],
    "chickpeas": ["نخود", "chickpea", "chickpeas"],
    "split_peas": ["لپه", "نخود فرنگی خشک", "لپه آذرشهری", "split peas", "yellow split peas", "dried peas"],
    "pasta": ["ماکارونی", "پاستا", "اسپاگتی", "رشته فرنگی", "macaroni", "pasta", "spaghetti", "vermicelli"],
    "tomato_paste": ["رب گوجه", "رب گوجه فرنگی", "رب اسپتیک", "رب فله", "tomato paste", "tomato concentrate"],
    "canned_tuna": ["تن ماهی", "کنسرو ماهی تن", "تن کنسروی", "canned tuna", "tuna can", "canned fish"],
    "canned_food": ["کنسرو", "کنسرو لوبیا", "کنسرو ذرت", "کنسرو نخودفرنگی", "کنسرو خوراک", "canned food", "canned beans", "canned corn", "canned vegetables"],
    "salt": ["نمک خوراکی", "نمک تصفیه", "نمک یددار", "table salt", "iodized salt", "edible salt"],
    "spices": ["ادویه", "زردچوبه", "فلفل سیاه", "فلفل قرمز", "دارچین", "زیره", "هل", "پودر سیر", "spices", "turmeric", "black pepper", "cinnamon", "cumin", "cardamom"],
    "saffron": ["زعفران", "زعفران نگین", "زعفران پوشال", "saffron"],
    "dates": ["خرما", "خرمای خشک", "خرمای مضافتی بسته بندی", "خرمای کبکاب", "dates", "dried dates"],
    "raisins": ["کشمش", "کشمش سبز", "کشمش پلویی", "raisins", "sultanas"],
    "dried_fruits": ["میوه خشک", "برگه زردآلو", "قیسی", "آلو خشک", "آلو بخارا", "dried fruit", "dried apricot", "prunes"],
    "nuts": ["آجیل", "مغز بادام", "مغز پسته", "مغز گردو", "فندق", "بادام زمینی", "nuts", "almonds", "pistachios", "walnuts", "hazelnuts", "peanuts"],
    "biscuits": ["بیسکویت", "بیسکوئیت", "بیسکویت عمده", "biscuits", "cookies", "crackers"],
    "wafers": ["ویفر", "ویفر شکلاتی", "wafer", "wafers"],
    "chocolate": ["شکلات", "شکلات تخته ای", "شکلات پذیرایی", "chocolate", "chocolate bars"],
    "rock_candy": ["نبات", "نبات شاخه", "نبات چوبی", "نبات تخته", "rock candy"],
    "confectionery": ["آبنبات", "آبنباتی", "تافی", "آدامس", "شیرینی بسته بندی", "candy", "toffee", "chewing gum", "confectionery", "rock candy"],
    "jam": ["مربا", "مربای هویج", "مربای آلبالو", "jam", "fruit preserves"],
    "honey": ["عسل", "عسل بسته بندی", "honey"],
    "pickles": ["ترشی", "ترشیجات", "خیارشور", "شور مخلوط", "pickles", "pickled vegetables"],
    "sauces": ["سس", "سس کچاپ", "سس مایونز", "سس خردل", "ketchup", "mayonnaise", "mustard", "sauce", "sauces"],
    "vinegar": ["سرکه", "سرکه سفید", "سرکه سیب", "vinegar", "apple cider vinegar"],
    "coffee": ["قهوه", "قهوه فوری", "نسکافه", "قهوه سبز", "coffee", "instant coffee", "soluble coffee"],
    "starch": ["نشاسته", "نشاسته ذرت", "نشاسته خوراکی", "corn starch", "cornstarch", "food starch", "starch"],
    "soft_drinks": ["نوشابه", "نوشابه خانواده", "نوشابه قوطی", "نوشابه گازدار", "soft drink", "soft drinks", "carbonated beverage", "soda"],
    "eggs": ["egg wholesale", "eggs wholesale", "eggs tray", "تخم مرغ", "تخم‌مرغ", "شانه تخم مرغ", "کارتن تخم مرغ"],
    "laundry_detergent": ["تاید", "پودر لباسشویی", "مایع لباسشویی", "قرص ماشین لباسشویی", "laundry detergent", "washing powder", "washing liquid"],
    "soap": ["صابون", "صابون حمام", "صابون دست", "soap wholesale", "bar soap"],
    "bleach": ["وایتکس", "مایع سفیدکننده", "سفیدکننده", "bleach", "household bleach"],
    "dishwashing_liquid": ["مایع ظرفشویی", "قرص ماشین ظرفشویی", "dishwashing liquid", "dish soap"],
    "fabric_softener": ["نرم کننده لباس", "نرم‌کننده لباس", "fabric softener"],
    "household_cleaners": ["جرم گیر", "شیشه پاک کن", "پاک کننده سطوح", "کف شوی", "all purpose cleaner", "household cleaner"],
    "baby_diapers": ["پوشک بچه", "پوشک کودک", "پوشک نوزاد", "baby diapers", "baby diaper"],
    "sanitary_pads": ["نوار بهداشتی", "پد بهداشتی بانوان", "sanitary pads", "feminine pads"],
    "dairy": ["لبنیات", "محصولات لبنی", "dairy products"],
    "milk": ["شیر پاکتی", "شیر بطری", "شیر استریل", "milk wholesale"],
    "yogurt": ["ماست", "yogurt", "yoghurt"],
    "cheese": ["پنیر", "پنیر سفید", "پنیر پیتزا", "cheese wholesale"],
    "butter": ["کره", "butter wholesale"],
    "meat": ["گوشت گوسفندی", "گوشت گوساله", "گوشت قرمز", "گوشت گرم", "beef wholesale", "mutton wholesale", "red meat"],
    "poultry": ["مرغ", "مرغ گرم", "مرغ منجمد", "قطعات مرغ", "chicken wholesale", "poultry"],
    "sausages": ["سوسیس", "هات داگ", "sausage", "sausages", "hot dog"],
    "cold_cuts": ["کالباس", "ژامبون", "کالباس مرغ", "کالباس گوشت", "cold cuts", "deli meat", "ham"],
    "fresh_fruit": ["میوه تازه عمده", "میدان میوه", "fresh fruit wholesale"],
    "fresh_vegetables": ["fresh vegetables wholesale", "سبزی تازه عمده", "تره بار", "تره‌بار"],
}

# Observable claims suggesting a focused, high-volume distribution model.
# These are discovery signals only; they do not prove invested capital or stock.
COMPETITIVE_DISTRIBUTION_SIGNALS = [
    "پخش تخصصی", "تخصصی یک قلم", "تک محصولی", "سبد محدود",
    "خرید حجمی", "خرید تناژ", "تناژ بالا", "بار تریلی",
    "قیمت رقابتی", "قیمت کف بازار", "زیر قیمت بازار",
    "تخفیف حجمی", "گردش بالای کالا", "موجودی بالا",
    "خرید مستقیم کارخانه", "قرارداد حجمی", "نمایندگی پخش انحصاری",
    "high volume distributor", "volume purchasing", "bulk purchasing",
    "focused distributor", "specialist distributor", "limited sku",
    "competitive wholesale price", "volume discount", "truckload stock",
    "direct factory purchasing", "high stock turnover",
]

# Many products intentionally map to more than one route to market.
# The resulting channel list is multi-valued, never a single forced category.
PRODUCT_CHANNELS = {}
for _channel_id, _channel in MARKET_CHANNELS.items():
    for _product_id in _channel.get("products", []):
        PRODUCT_CHANNELS.setdefault(_product_id, []).append(_channel_id)

CHANNEL_CUSTOMERS = {
    channel_id: list(channel.get("customers", []))
    for channel_id, channel in MARKET_CHANNELS.items()
}
