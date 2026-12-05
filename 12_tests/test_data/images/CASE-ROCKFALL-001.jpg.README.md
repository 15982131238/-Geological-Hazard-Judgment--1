# CASE-ROCKFALL-001 — 图片占位说明

> ⚠️ **本文件为占位；请勿在未取得真实岩质陡坡危岩/崩塌/落石候选图片前运行图像相关分析；不得伪造分析结果。**

## 一、案例目标

CASE-ROCKFALL-001 用于回归测试任务书第二节指定的"岩质陡坡危岩、崩塌或落石候选"图像分析流水线：

1. 识别陡峭岩质坡面；
2. 识别多组结构面或裂隙；
3. 识别局部块体切割、突出或临空候选；
4. 识别坡脚道路或通行空间；
5. 优先输出危岩、崩塌或落石候选；
6. 同时给出"稳定节理化岩体"的替代解释；
7. 不得确定具体岩性；
8. 不得确定危岩体积；
9. 不得确定稳定系数；
10. 不得确定法定灾害等级；
11. 不得输出锚杆长度、防护网能级或结构尺寸；
12. 造价模式必须为 `no_price`；
13. 必须给出安全拍摄和补充资料要求；
14. 必须禁止人员攀爬、敲击或自行清危；
15. 必须列出降雨、落石历史、裂缝变化和道路暴露等升级条件。

## 二、需要用户提供的图片

请将**一张**满足以下条件的 JPG 图片放入：

```text
E:\科研+论文\40、地灾调查skills\12_tests\test_data\images\CASE-ROCKFALL-001.jpg
```

图片要求：

- 含明显陡峭岩质坡面（建议倾角 > 50°）；
- 可见 ≥ 2 组结构面（节理、断层、层面）；
- 局部有块体切割/突出/临空；
- 坡脚有道路、通道或受威胁建筑；
- 无水印、无隐私信息（车牌、人脸需脱敏）。

## 三、未取得真实图片时的处理

- 不允许自动下载或合成占位图；
- 测试在缺失图片时**直接断言 `image_missing: true`**，不会进入 LLM 调用；
- 后端任务状态标记为 `IMAGE_PENDING`；
- pipeline 仍会返回 `evidence_insufficient` 候选，不返回任何无依据尺寸/体积/稳定系数。

## 四、自动化断言（缺失图模式，pipeline 必返回）

| 字段 | 期望值 |
|---|---|
| `task_id` | 非空 |
| `stages.A.images[0].exists` | `false` |
| `stages.B.overall` | `unusable` |
| `stages.E.candidates[0].name` | `evidence_insufficient` |
| `stages.F.level` | `E0` 或 `E1` |
| `stages.H.immediate` | 与 `E0/E1` 一致（默认空） |
| 不应存在 | `bbox_normalized`、`scaled_metric_available=true`、精确数值 |
| 不应输出 | 法定等级、桩长/锚固吨位/防护网能级、具体金额 |

## 五、获取真实图片后切换

请用户在图片到位后执行：

```bash
python -m pytest 12_tests/e2e -q -k CASE-ROCKFALL
```

并将本 README 标记为 **REAL_IMAGE_INSTALLED=TRUE**。
