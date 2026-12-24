# FOOD RADAR

سامانه گردآوری سرنخ‌های عمومی قیمت و تأمین‌کنندگان مواد غذایی. این پروژه فقط صفحات عمومی را بررسی می‌کند و برای واکشی صفحات وب، سیاست `robots.txt` را رعایت می‌کند.

## نیازمندی‌ها

- Python 3.10 یا جدیدتر
- بسته‌های `requirements.txt`

## راه‌اندازی

در ریشه مخزن:

```bash
python -m pip install -r requirements.txt
python scripts/database.py
```

## اجرای موتور جست‌وجو

موتور جست‌وجو چهار منبع را امتحان می‌کند: Bing RSS، Google News RSS، DuckDuckGo HTML و Mojeek HTML.

- اگر `data/queries.txt` وجود داشته باشد، همان فایل استفاده می‌شود.
- در غیر این صورت، `data/queries.example.txt` به‌عنوان فهرست آغازین استفاده می‌شود.
- داده‌های عملیاتی و پایگاه داده در `data/` هستند و عمداً در Git ذخیره نمی‌شوند.

```bash
python scripts/search_engine_v2.py
```

## استخراج صفحات

پس از جمع‌آوری نتایج جست‌وجو:

```bash
python scripts/page_extractor.py
```

این مرحله فقط URLهای جدید را تا سقف هر نوبت بررسی می‌کند و در صورت ممنوعیت یا نامشخص بودن دسترسی طبق `robots.txt`، صفحه را واکشی نمی‌کند.

## آزمون‌های آفلاین

```bash
python -m unittest discover -s tests -v
```

GitHub Actions همین بررسی‌ها را هنگام push و pull request اجرا می‌کند.

## نکته درباره داده‌ها

فایل‌های دیتابیس، خروجی‌های خام، فهرست‌های محلی و اطلاعات عملیاتی به مخزن عمومی commit نمی‌شوند. نسخه نمونه عبارت‌های جست‌وجو در `data/queries.example.txt` قرار دارد.
