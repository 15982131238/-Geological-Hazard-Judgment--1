// 14_miniapp/static/mock-data.js
// MOCK 默认数据；开启 MOCK 模式时由 api.js 返回。

window.GEOHAZARD_MOCK = window.GEOHAZARD_MOCK || {
  view: {
    version: "2.1.0",
    task_id: "mock_task",
    screen_state: "WAITING_FOR_USER_INPUT",
    risk_card: {
      emergency_level: "E1",
      is_statutory_grade: false,
      headline: "现场信息需进一步确认",
      plain_text: "已收到 1 张图片与 18 字描述，请补充几个关键问题。",
      risk_token: "E1"
    },
    primary_findings: ["暴露层为碎屑岩，节理组发育", "坡脚未见明显历史堆积", "水系不明确"],
    immediate_actions: ["请勿靠近裂缝或危岩", "在安全位置补拍全景与坡脚"],
    prohibited_actions: ["攀爬、敲击、自行清危。"],
    next_questions: [
      {
        question_id: "is_occurring",
        question: "是否正在掉石头、流水、滑动？",
        reason: "用于紧急等级判定",
        type: "single_choice",
        options: [
          { value: "no", label: "没有" },
          { value: "yes_slow", label: "正在但缓慢" },
          { value: "yes_fast", label: "快速/大量" }
        ],
        required: true,
        affects_modules: ["emergency_screening", "action_plan"],
        safety_note: "加速或大量发生时立即撤离并报警"
      },
      {
        question_id: "threaten_people",
        question: "是否直接威胁人员或通行？",
        reason: "用于暴露度判定",
        type: "yes_no",
        options: [
          { value: "yes", label: "是" },
          { value: "no", label: "否" }
        ],
        required: true,
        affects_modules: ["exposure", "urgency"]
      },
      {
        question_id: "recent_change",
        question: "近期是否有明显变化？",
        reason: "用于升级条件",
        type: "single_choice",
        options: [
          { value: "none", label: "没有" },
          { value: "slow", label: "缓慢" },
          { value: "fast", label: "近 24h 明显" }
        ],
        required: true,
        affects_modules: ["emergency_screening"]
      }
    ],
    missing_information: ["比例尺", "降雨与历史变化", "坡脚受威胁对象详情"],
    next_actions: [
      { action_id: "answer", label: "回答几道关键问题", kind: "submit_questions", primary: true },
      { action_id: "more_photos", label: "补拍关键照片", kind: "request_more_photos" },
      { action_id: "report", label: "查看专业报告", kind: "open_professional_report" }
    ],
    ui_flags: {
      show_professional_report_button: true,
      show_parameter_review_button: true,
      show_treatment_review_button: false,
      show_cost_input_button: true,
      allow_numeric_cost_now: false,
      show_expert_review_button: true
    }
  },

  evidence: {
    task_id: "mock_task",
    version: "2.0.0",
    items: [
      {
        annotation_id: "ANN-1",
        image_id: "mock_img",
        shape: "rectangle",
        coordinates: [[0.30, 0.20], [0.62, 0.55]],
        kind: "direct_evidence",
        label: "可见裂隙",
        linked_obs_id: "OBS-001",
        do_not_measure: true
      },
      {
        annotation_id: "ANN-2",
        image_id: "mock_img",
        shape: "rectangle",
        coordinates: [[0.70, 0.30], [0.85, 0.55]],
        kind: "ai_inference",
        label: "推断：危岩块体",
        linked_obs_id: "OBS-002",
        do_not_measure: true
      },
      {
        annotation_id: "ANN-3",
        image_id: "mock_img",
        shape: "rectangle",
        coordinates: [[0.15, 0.65], [0.65, 0.80]],
        kind: "uncertain_area",
        label: "不确定区（比例尺缺失）",
        linked_obs_id: "OBS-003"
      }
    ]
  },

  treatments: {
    task_id: "mock_task",
    options: [
      { option_id: "TO-AVOID", name: "避让/搬迁", applies_when: ["E3或E4持续未能控制", "承灾体敏感"], excludes_when: ["受威胁对象少或易管控"], main_components: ["人员/设备撤离", "警戒围栏", "搬迁评估"], cost_level: "L4", recommendation_level: "consider", human_review_status: "pending" },
      { option_id: "TO-MITIGATE", name: "应急缓解（清危+被动防护）", applies_when: ["落石频次上升", "承灾体需要短期保护"], excludes_when: ["无比例尺/无现场勘查"], main_components: ["专业清危", "被动防护网", "落石槽"], cost_level: "L3", recommendation_level: "consider", human_review_status: "pending" },
      { option_id: "TO-STRUCTURE", name: "工程治理（待勘查后）", applies_when: ["E2及以上", "原因与发展趋势已初步判断"], excludes_when: ["未经勘查", "缺乏稳定系数与材料参数"], main_components: ["抗滑桩/锚固（依勘查）", "截排水", "监测"], cost_level: "L5", recommendation_level: "info", human_review_status: "pending" }
    ],
    max_primary: 3
  },

  param_review: {
    version: "2.1.0",
    task_id: "mock_task",
    scale_reference_present: false,
    modules: [
      { module_id: "slope_env", label: "坡体与环境", items: [
        { param_id: "slope_height_m", label: "坡高 m", ai_value: null, confidence: "very_low", scale_missing: true, human_status: "needs_field_verification" },
        { param_id: "slope_angle_deg", label: "坡度°", ai_value: null, confidence: "very_low", scale_missing: true, human_status: "needs_field_verification" }
      ]},
      { module_id: "rock_soil", label: "岩土体", items: [
        { param_id: "rock_mass", label: "岩组/风化", ai_value: null, confidence: "low", human_status: "unreviewed" }
      ]},
      { module_id: "structure_joint", label: "裂隙与结构面", items: [
        { param_id: "joint_set", label: "节理分组", ai_value: null, confidence: "low", human_status: "unreviewed" }
      ]},
      { module_id: "deformation_falling", label: "变形与掉块", items: [
        { param_id: "fall_history", label: "落石/崩塌历史", ai_value: null, confidence: "low", human_status: "unreviewed" }
      ]},
      { module_id: "water_drainage", label: "水与排水", items: [
        { param_id: "rainfall", label: "近期降雨", ai_value: null, confidence: "low", human_status: "unreviewed" }
      ]},
      { module_id: "exposure", label: "承灾体", items: [
        { param_id: "people_at_risk", label: "受威胁人员/设施", ai_value: null, confidence: "low", human_status: "unreviewed" }
      ]},
      { module_id: "protection", label: "防护设施", items: [
        { param_id: "existing", label: "已有防护", ai_value: null, confidence: "low", human_status: "unreviewed" }
      ]}
    ]
  },

  cost_readiness_l0: {
    version: "2.1.0", task_id: "mock_task", ready: false, level: "L0",
    required_fields: ["region", "price_base_date", "quantity_basis", "treatment_options", "scale_reference", "parameters_confirmed"],
    satisfied_fields: [], missing_fields: ["region", "price_base_date", "quantity_basis", "treatment_options", "scale_reference", "parameters_confirmed"],
    data_completeness_score: 0, next_required_to_level_up: ["region", "price_base_date", "quantity_basis", "treatment_options", "scale_reference", "parameters_confirmed"],
    estimated_added_cost_to_level_up: null
  },

  cost_readiness_l2: {
    version: "2.1.0", task_id: "mock_task", ready: true, level: "L2",
    required_fields: ["region", "price_base_date", "quantity_basis", "treatment_options", "scale_reference", "parameters_confirmed"],
    satisfied_fields: ["region", "price_base_date", "quantity_basis", "treatment_options", "scale_reference", "parameters_confirmed"],
    missing_fields: [],
    data_completeness_score: 1, next_required_to_level_up: [],
    estimated_added_cost_to_level_up: 1200000
  }
};

window.GEOHAZARD_COPYWRITING = window.GEOHAZARD_COPYWRITING || {
  safety_banner: "请站在安全位置拍摄，不要靠近裂缝、危岩、陡坡边缘或落石影响区。",
  description_placeholder: "请简单说说什么时候发现、最近有没有变化、是否掉石头或开裂。",
  disclaimer: "本系统仅用于辅助初筛与决策，不构成法定灾害等级认定。请以有资质单位出具的正式意见为准。",
  upload_hint: "点击上传，或长按连拍多张",
  states: {
    DRAFT: "草稿",
    UPLOADING: "正在上传图片",
    QUEUED: "排队分析",
    IMAGE_CHECKING: "检查图片质量与隐私",
    SAFETY_SCREENING: "紧急安全筛查",
    ANALYZING: "AI 正在分析",
    WAITING_FOR_USER_INPUT: "等待您回答几个关键问题",
    GENERATING_REPORT: "生成结果总览",
    PENDING_PROFESSIONAL_REVIEW: "等待专业人员审核",
    APPROVED: "已通过审核",
    COMPLETED: "已完成",
    FAILED: "发生错误",
    CANCELLED: "已取消"
  }
};
