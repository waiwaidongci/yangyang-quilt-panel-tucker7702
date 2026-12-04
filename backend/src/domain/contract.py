"""Input contract for 拼布保温罩热响应复查."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-quilt-panel-tucker'
TITLE = '拼布保温罩热响应复查'
METHOD = 'Tucker 张量压缩（截断 HOSVD）'
TEAM = '漆桥个体手作社五位保温罩缝制员和拼片检测台'
WORKFLOW = '成件在均匀低温台上测试不同罩区、时间和压合条件的表面读数。旧表分别看三条均值，漏掉边缝在加压后的局部偏差，复查还要翻找每个罩区的升温段。'
DOWNSTREAM = ('交接张量因子、低秩重建偏差和按罩件弱点及工位换夹成本分配的局部复测单；'
              '获批后可用同一套因子复测罩格：归零与开夹按入账顺序，读数共用校准单零偏，'
              '标准片收窄零偏，证据相悖即停派。')
RESOURCE = 'quilt-cover-thermal-trials'
SAMPLE_FILE = 'qiqiao-cover-mat-response-b25.json'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    cover: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    design: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    zone: int = Field(ge=0, le=2)
    time_step: int = Field(ge=0, le=3)
    press_level: int = Field(ge=0, le=2)
    rise_c: float = Field(ge=0, le=25)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    rank_limit: int = Field(2, ge=1, le=2)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows


RULE = {"metric": 'holdout_reconstruction_rmse_c', "operator": '<=', "threshold": 0.40,
        "success_action": 'release_quilt_cover_patch_checks', "fallback_action": 'repeat_blanket_fixture_sweep'}

REVIEW_LINE_C = 0.42
COUPON_TOLERANCE_C = 0.02
RETEST_RULE = ("复测沿用获批张量因子估温；同次归零的读数共用校准单内的同一零偏；"
               "估温与原重建的绝对差可能跨复查线时先留疑；剩余夹次可测罩格或标准片，"
               "下一夹挑最坏读数下能定案最多格的；归零与开夹按入账先后，已开夹照扣次数，"
               "迟到回执仍约束开夹时的零偏；回执重试不重复记；回读能查各格判定范围；"
               "证据对不上就停派。")


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
