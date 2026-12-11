"""本地素材标签库。

千川开放平台没有自定义素材标签的读写接口（实测 8 个候选路径全部 404），
只有只读的素材评估标签，所以直播计划视频素材的标签在这里自建。

语义约束（产品明确要求）：
- 标签只支持新建 / 删除，**不提供改名**。要改只能删掉重建，
  本模块因此刻意不实现任何 update/rename 函数。
- 素材与标签的绑定同样只有添加 / 移除，没有「修改」语义；
  重复绑定幂等（唯一键兜底）。
- 本标签库与千川后台「素材管理 → 标签管理」**互不同步**，删改只影响本地。
"""
import logging

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.live import MaterialTag, MaterialTagLink

logger = logging.getLogger(__name__)

NAME_MAX_LEN = 16


def list_tags(db: Session, advertiser_id: str) -> list[dict]:
    """账户下全部标签，带被绑定素材数（用于标签管理弹窗展示）。"""
    counts = dict(
        db.execute(
            select(MaterialTagLink.tag_id, func.count(MaterialTagLink.id))
            .where(MaterialTagLink.advertiser_id == advertiser_id)
            .group_by(MaterialTagLink.tag_id)
        ).all()
    )
    rows = db.scalars(
        select(MaterialTag)
        .where(MaterialTag.advertiser_id == advertiser_id)
        .order_by(MaterialTag.id.asc())
    ).all()
    # 新建置顶：按创建时间倒序。同一秒内创建的标签视为同一批（如 Excel 批量导入），
    # 稳定排序会保留它们原有的导入顺序，避免把已有标签的顺序打乱。
    rows = sorted(rows, key=lambda row: row.created_at.replace(microsecond=0), reverse=True)
    return [
        {
            "id": row.id,
            "name": row.name,
            "materialCount": int(counts.get(row.id, 0)),
            "createdAt": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
        }
        for row in rows
    ]


def create_tag(db: Session, advertiser_id: str, name: str, operator: str = "") -> dict:
    """新建标签；重名直接报错，不做覆盖。"""
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("标签名不能为空")
    if len(clean) > NAME_MAX_LEN:
        raise ValueError(f"标签名不能超过 {NAME_MAX_LEN} 个字")
    if "," in clean or "，" in clean:
        # 素材行上的 tags 字段用英文逗号拼接，名字里带逗号会破坏展示
        raise ValueError("标签名不能包含逗号")
    exists = db.scalars(
        select(MaterialTag).where(
            MaterialTag.advertiser_id == advertiser_id, MaterialTag.name == clean
        )
    ).first()
    if exists is not None:
        raise ValueError("标签已存在")
    row = MaterialTag(advertiser_id=advertiser_id, name=clean, created_by=operator or "")
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id, "name": row.name, "materialCount": 0}


def delete_tag(db: Session, advertiser_id: str, tag_id: int) -> None:
    """删除标签并级联清除其绑定关系（没有改名接口，改 = 删了重建）。"""
    row = db.get(MaterialTag, tag_id)
    if row is None or row.advertiser_id != advertiser_id:
        raise LookupError("标签不存在")
    db.execute(
        delete(MaterialTagLink).where(
            MaterialTagLink.advertiser_id == advertiser_id,
            MaterialTagLink.tag_id == tag_id,
        )
    )
    db.delete(row)
    db.commit()


def _assert_tags(db: Session, advertiser_id: str, tag_ids: list[int]) -> list[int]:
    wanted = sorted({int(item) for item in tag_ids if str(item).isdigit()})
    if not wanted:
        return []
    found = set(
        db.scalars(
            select(MaterialTag.id).where(
                MaterialTag.advertiser_id == advertiser_id, MaterialTag.id.in_(wanted)
            )
        ).all()
    )
    missing = [item for item in wanted if item not in found]
    if missing:
        raise ValueError(f"标签不存在：{missing}")
    return wanted


def bind(db: Session, advertiser_id: str, material_ids: list[str], tag_ids: list[int]) -> dict:
    """给素材添加标签（幂等，已绑定的跳过）。"""
    materials = [str(item).strip() for item in material_ids if str(item).strip()]
    tags = _assert_tags(db, advertiser_id, tag_ids)
    if not materials or not tags:
        return {"added": 0}
    pairs = {(tag_id, material_id) for tag_id, material_id in _existing(db, advertiser_id, materials)}
    added = 0
    for tag_id in tags:
        for material_id in materials:
            if (tag_id, material_id) in pairs:
                continue
            db.add(
                MaterialTagLink(
                    advertiser_id=advertiser_id, material_id=material_id, tag_id=tag_id
                )
            )
            added += 1
    db.commit()
    return {"added": added}


def unbind(db: Session, advertiser_id: str, material_ids: list[str], tag_ids: list[int]) -> dict:
    """移除素材上的标签（不存在的关系忽略）。"""
    materials = [str(item).strip() for item in material_ids if str(item).strip()]
    tags = [int(item) for item in tag_ids if str(item).isdigit()]
    if not materials or not tags:
        return {"removed": 0}
    result = db.execute(
        delete(MaterialTagLink).where(
            MaterialTagLink.advertiser_id == advertiser_id,
            MaterialTagLink.material_id.in_(materials),
            MaterialTagLink.tag_id.in_(tags),
        )
    )
    db.commit()
    return {"removed": int(result.rowcount or 0)}


def _existing(db: Session, advertiser_id: str, material_ids: list[str]) -> list[tuple[int, str]]:
    return list(
        db.execute(
            select(MaterialTagLink.tag_id, MaterialTagLink.material_id).where(
                MaterialTagLink.advertiser_id == advertiser_id,
                MaterialTagLink.material_id.in_(material_ids),
            )
        ).all()
    )


def tags_by_material(
    db: Session, advertiser_id: str, material_ids: list[str]
) -> dict[str, list[dict]]:
    """批量取素材的标签：[{id,name}]，按标签创建顺序。"""
    ids = [str(item) for item in material_ids if str(item)]
    if not ids:
        return {}
    rows = db.execute(
        select(MaterialTagLink.material_id, MaterialTag.id, MaterialTag.name)
        .join(MaterialTag, MaterialTag.id == MaterialTagLink.tag_id)
        .where(
            MaterialTagLink.advertiser_id == advertiser_id,
            MaterialTagLink.material_id.in_(ids),
            MaterialTag.advertiser_id == advertiser_id,
        )
        .order_by(MaterialTag.id.asc())
    ).all()
    mapping: dict[str, list[dict]] = {}
    for material_id, tag_id, name in rows:
        mapping.setdefault(str(material_id), []).append({"id": tag_id, "name": name})
    return mapping


def material_ids_for_tags(
    db: Session, advertiser_id: str, tag_ids: list[int]
) -> set[str] | None:
    """按标签取素材 id 集合；未传标签返回 None（表示不过滤）。"""
    wanted = [int(item) for item in tag_ids if str(item).isdigit()]
    if not wanted:
        return None
    return {
        str(item)
        for item in db.scalars(
            select(MaterialTagLink.material_id).where(
                MaterialTagLink.advertiser_id == advertiser_id,
                MaterialTagLink.tag_id.in_(wanted),
            )
        ).all()
    }
