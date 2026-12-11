"""人群定向候选数据：地域逐级下钻、达人类目树、达人搜索/推荐。

平台接口返回的编码/ID 原样透出，不做补位、不做猜测；数据变化很慢，统一走进程内 TTL 缓存。
"""

import threading
import time

from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source

# 行政层级：只有前三层还能继续下钻，街道层不再展开
NEXT_LEVEL = {
    "NONE": "ONE_LEVEL",
    "ONE_LEVEL": "TWO_LEVEL",
    "TWO_LEVEL": "THREE_LEVEL",
    "THREE_LEVEL": "FOUR_LEVEL",
}
LEVELS_WITH_CHILDREN = {"ONE_LEVEL", "TWO_LEVEL", "THREE_LEVEL"}

REGION_TTL = 7 * 24 * 3600
CATEGORY_TTL = 6 * 3600
SEARCH_TTL = 5 * 60
RECOMMEND_TTL = 3600


class AudienceOptionError(RuntimeError):
    """候选数据拉取失败，接口层转成 502。"""


class _TTLCache:
    def __init__(self) -> None:
        self._rows: dict[tuple, tuple[float, object]] = {}
        self._lock = threading.Lock()

    def get(self, key: tuple):
        with self._lock:
            row = self._rows.get(key)
            if not row:
                return None
            expires_at, value = row
            if expires_at <= time.time():
                self._rows.pop(key, None)
                return None
            return value

    def set(self, key: tuple, value, ttl: int) -> None:
        with self._lock:
            self._rows[key] = (time.time() + ttl, value)


_cache = _TTLCache()


def _data(call, action: str):
    result = call()
    if result.get("status") != SourceStatus.OK:
        raise AudienceOptionError(result.get("message") or f"{action}失败")
    return result.get("data") or {}


def _pick_node(districts: list[dict], code: str) -> dict | None:
    for item in districts or []:
        if str(item.get("code")) == str(code):
            return item
        found = _pick_node(item.get("sub_districts") or [], code)
        if found:
            return found
    return None


def list_regions(db, parent_code: str, advertiser_id: str) -> dict:
    """按父级 code 拉下一级；只返回平台原始 code/name/level，并标记是否有下级。"""
    parent = (parent_code or "CN").strip().upper()
    cache_key = ("regions", parent)
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached

    source = get_metrics_source(db)
    if parent == "CN":
        data = _data(
            lambda: source.get_admin_regions(advertiser_id, ["CN"], "ONE_LEVEL"),
            "查询行政区划",
        )
        node = _pick_node(data.get("districts") or [], "CN")
        parent_level = (node or {}).get("level") or "NONE"
    else:
        data = _data(
            lambda: source.get_admin_regions(advertiser_id, [parent], "NONE"),
            "查询行政区划",
        )
        node = _pick_node(data.get("districts") or [], parent)
        if node is None:
            raise AudienceOptionError(f"未找到行政编码 {parent}")
        parent_level = node.get("level") or "NONE"
        next_level = NEXT_LEVEL.get(parent_level)
        if next_level:
            data = _data(
                lambda: source.get_admin_regions(advertiser_id, [parent], next_level),
                "查询行政区划",
            )
            node = _pick_node(data.get("districts") or [], parent) or node

    items = [
        {
            "code": str(child.get("code")),
            "name": child.get("name"),
            "level": child.get("level"),
            "hasChildren": child.get("level") in LEVELS_WITH_CHILDREN,
        }
        for child in (node or {}).get("sub_districts") or []
    ]
    result = {"parentCode": parent, "parentLevel": parent_level, "items": items}
    _cache.set(cache_key, result, REGION_TTL)
    return result


def list_cities(db, advertiser_id: str) -> dict:
    """一次返回全部城市及其所属省份，供前端「发展划分」按等级映射到具体 code。"""
    cached = _cache.get(("cities",))
    if cached is not None:
        return cached
    source = get_metrics_source(db)
    data = _data(
        lambda: source.get_admin_regions(advertiser_id, ["CN"], "TWO_LEVEL"),
        "查询行政区划",
    )
    districts = data.get("districts") or []
    country = districts[0] if districts else {}
    rows = []
    for province in country.get("sub_districts") or []:
        for city in province.get("sub_districts") or []:
            if not city.get("code") or not city.get("name"):
                continue
            rows.append(
                {
                    "code": str(city.get("code")),
                    "name": city.get("name"),
                    "provinceCode": str(province.get("code")),
                    "provinceName": province.get("name"),
                }
            )
    result = {"cities": rows}
    _cache.set(("cities",), result, REGION_TTL)
    return result


def _category_tree(items: list[dict]) -> list[dict]:
    return [
        {
            "id": item.get("id"),
            "name": item.get("value"),
            "fansNum": item.get("fans_num_str"),
            "coverNum": item.get("cover_num_str"),
            "children": _category_tree(item.get("children") or []),
        }
        for item in items or []
        if item.get("id")
    ]


def get_categories(db, advertiser_id: str, behaviors: list[str] | None = None) -> dict:
    behaviors = behaviors or []
    cache_key = ("categories", advertiser_id, tuple(behaviors))
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached
    source = get_metrics_source(db)
    data = _data(
        lambda: source.get_aweme_categories(advertiser_id, behaviors),
        "查询达人类目",
    )
    result = {"categories": _category_tree(data.get("categories") or [])}
    _cache.set(cache_key, result, CATEGORY_TTL)
    return result


def _author_rows(items: list[dict]) -> list[dict]:
    return [
        {
            "labelId": item.get("label_id"),
            "authorName": item.get("author_name"),
            "awemeId": item.get("aweme_id"),
            "avatar": item.get("avatar"),
            "categoryName": item.get("category_name"),
            "fansCount": item.get("total_fans_num_str"),
            "coverCount": item.get("cover_num_str"),
        }
        for item in items or []
        if item.get("label_id")
    ]


def search_authors(
    db, advertiser_id: str, keyword: str, behaviors: list[str] | None = None
) -> dict:
    keyword = (keyword or "").strip()
    if not keyword:
        raise AudienceOptionError("请输入达人搜索关键词")
    behaviors = behaviors or []
    cache_key = ("authors-search", advertiser_id, keyword, tuple(behaviors))
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached
    source = get_metrics_source(db)
    data = _data(
        lambda: source.search_aweme_authors(advertiser_id, keyword, behaviors),
        "搜索达人",
    )
    rows = [author for group in data.get("list") or [] for author in group.get("authors") or []]
    result = {"keyword": keyword, "authors": _author_rows(rows)}
    _cache.set(cache_key, result, SEARCH_TTL)
    return result


def recommend_authors(
    db, advertiser_id: str, category_id: int, behaviors: list[str] | None = None
) -> dict:
    behaviors = behaviors or []
    cache_key = ("authors-recommend", advertiser_id, int(category_id), tuple(behaviors))
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached
    source = get_metrics_source(db)
    data = _data(
        lambda: source.get_aweme_category_authors(advertiser_id, int(category_id), behaviors),
        "查询类目推荐达人",
    )
    result = {"categoryId": int(category_id), "authors": _author_rows(data.get("authors") or [])}
    _cache.set(cache_key, result, RECOMMEND_TTL)
    return result

