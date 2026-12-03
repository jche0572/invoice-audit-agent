"""报销制度中的数值标准，供生成器和核对工具共用。"""

# ---------- 通用规则 ----------

EXPIRY_DAYS = 90  # P01 报销时限
AMOUNT_TOLERANCE = 0.01  # P04 金额误差
LARGE_AMOUNT = 5000  # P11 大额报销

# ---------- 分类标准 ----------

MEAL_LIMIT_PER_PERSON = 200  # P05 人均上限
TIER1_CITIES = ["北京", "上海", "广州", "深圳"]
HOTEL_LIMIT = {"tier1": 600, "other": 400}  # P06 每晚上限
TRANSPORT_LIMIT = 300  # P07 单张上限
OFFICE_LIMIT = 2000  # P08 单张上限
