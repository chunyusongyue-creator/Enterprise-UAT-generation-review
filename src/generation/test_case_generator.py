from src.models.requirement import Requirement
from src.models.scenario import Scenario
from src.models.test_case import TestCase


class TestCaseGenerator:

    @staticmethod
    def generate(
        requirement: Requirement,
        scenario: Scenario,
        case_number: int
    ) -> TestCase:

        test_case_id = f"TC-{case_number:03d}"

        allowed_types = {
            "Positive",
            "Negative",
            "Boundary"
        }

        if scenario.scenario_type not in allowed_types:
            raise ValueError(
                f"Unsupported scenario type: "
                f"{scenario.scenario_type}"
            )

        # =================================================
        # REQ-001 客户注册和登录
        # =================================================
        if requirement.requirement_id == "REQ-001":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户尚未登录系统"
                ]

                test_data = {
                    "用户名": "test_user",
                    "密码": "Valid123"
                }

                test_steps = [
                    "进入登录页面",
                    "输入有效用户名和密码",
                    "点击登录"
                ]

                expected_result = (
                    "系统验证成功，客户成功登录"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户尚未登录系统"
                ]

                test_data = {
                    "用户名": "test_user",
                    "密码": "错误密码"
                }

                test_steps = [
                    "进入登录页面",
                    "输入正确用户名和错误密码",
                    "点击登录"
                ]

                expected_result = (
                    "系统拒绝登录并提示用户名或密码错误"
                )

            else:
                preconditions = [
                    "客户尚未登录系统"
                ]

                test_data = {
                    "用户名": "",
                    "密码": ""
                }

                test_steps = [
                    "进入登录页面",
                    "用户名和密码保持为空",
                    "点击登录"
                ]

                expected_result = (
                    "系统不允许登录，并提示必填字段不能为空"
                )

        # =================================================
        # REQ-002 填写贷款申请
        # =================================================
        elif requirement.requirement_id == "REQ-002":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已登录系统"
                ]

                test_data = {
                    "姓名": "张三",
                    "身份证号": "110101199001011234",
                    "手机号": "13800138000",
                    "职业": "公司职员",
                    "月收入": "10000",
                    "贷款金额": "100000",
                    "贷款期限": "12个月",
                    "贷款用途": "装修"
                }

                test_steps = [
                    "进入个人消费贷款申请页面",
                    "填写完整的贷款申请信息",
                    "确认申请信息",
                    "点击提交"
                ]

                expected_result = (
                    "系统成功接收贷款申请"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户已登录系统"
                ]

                test_data = {
                    "姓名": "",
                    "贷款金额": "100000"
                }

                test_steps = [
                    "进入贷款申请页面",
                    "仅填写部分申请信息",
                    "点击提交"
                ]

                expected_result = (
                    "系统拒绝提交并提示必填信息不完整"
                )

            else:
                preconditions = [
                    "客户已登录系统"
                ]

                test_data = {
                    "贷款金额": "1000"
                }

                test_steps = [
                    "进入贷款申请页面",
                    "填写完整贷款申请信息",
                    "输入贷款金额1000元",
                    "点击提交"
                ]

                expected_result = (
                    "系统接受最低允许贷款金额1000元"
                )

        # =================================================
        # REQ-003 信息校验
        # =================================================
        elif requirement.requirement_id == "REQ-003":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已进入贷款申请页面"
                ]

                test_data = {
                    "身份证号": "110101199001011234",
                    "手机号": "13800138000"
                }

                test_steps = [
                    "输入格式正确的身份证号",
                    "输入格式正确的手机号",
                    "填写其他必填字段",
                    "提交申请"
                ]

                expected_result = (
                    "系统通过格式校验并允许提交"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户已进入贷款申请页面"
                ]

                test_data = {
                    "身份证号": "123",
                    "手机号": "abc"
                }

                test_steps = [
                    "输入错误格式的身份证号和手机号",
                    "填写其他必填字段",
                    "点击提交"
                ]

                expected_result = (
                    "系统拒绝提交并提示身份证号或手机号格式错误"
                )

            else:
                preconditions = [
                    "客户已进入贷款申请页面"
                ]

                test_data = {
                    "手机号": ""
                }

                test_steps = [
                    "填写其他必填字段",
                    "手机号保持为空",
                    "点击提交"
                ]

                expected_result = (
                    "系统提示手机号为必填字段并禁止提交"
                )

        # =================================================
        # REQ-004 贷款金额
        # =================================================
        elif requirement.requirement_id == "REQ-004":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已进入贷款申请页面"
                ]

                test_data = {
                    "贷款金额": "100000"
                }

                test_steps = [
                    "输入贷款金额100000元",
                    "填写其他必填信息",
                    "提交申请"
                ]

                expected_result = (
                    "系统接受该贷款金额"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户已进入贷款申请页面"
                ]

                test_data = {
                    "贷款金额": "500001"
                }

                test_steps = [
                    "输入贷款金额500001元",
                    "填写其他必填信息",
                    "点击提交"
                ]

                expected_result = (
                    "系统拒绝提交并提示贷款金额超过最高限制"
                )

            else:
                preconditions = [
                    "客户已进入贷款申请页面"
                ]

                test_data = {
                    "最低金额": "1000",
                    "最高金额": "500000"
                }

                test_steps = [
                    "输入最低贷款金额1000元",
                    "确认系统允许该金额",
                    "输入最高贷款金额500000元",
                    "确认系统允许该金额"
                ]

                expected_result = (
                    "系统接受1000元和500000元两个合法边界金额"
                )

        # =================================================
        # REQ-005 贷款期限
        # =================================================
        elif requirement.requirement_id == "REQ-005":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已进入贷款申请页面"
                ]

                test_data = {
                    "贷款期限": "12个月"
                }

                test_steps = [
                    "打开贷款期限选项",
                    "选择12个月",
                    "填写其他必填信息",
                    "提交申请"
                ]

                expected_result = (
                    "系统接受12个月贷款期限"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户已进入贷款申请页面"
                ]

                test_data = {
                    "贷款期限": "18个月"
                }

                test_steps = [
                    "打开贷款期限选项",
                    "尝试输入或选择18个月",
                    "提交申请"
                ]

                expected_result = (
                    "系统拒绝不支持的贷款期限"
                )

            else:
                preconditions = [
                    "客户已登录系统",
                    "客户已进入贷款申请页面"
                ]

                test_data = {
                    "最短期限": "6个月",
                    "最长期限": "60个月"
                }

                test_steps = [
                    "打开贷款期限选择列表",
                    "选择最短期限6个月并确认",
                    "重新打开贷款期限选择列表",
                    "选择最长期限60个月并确认"
                ]

                expected_result = (
                    "系统允许选择6个月和60个月，"
                    "并且贷款期限列表仅提供"
                    "6、12、24、36、60个月"
                )

        # =================================================
        # REQ-006 重复申请
        # =================================================
        elif requirement.requirement_id == "REQ-006":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已登录系统",
                    "客户当前没有正在审核中的贷款申请"
                ]

                test_data = {
                    "当前审核中申请数量": "0"
                }

                test_steps = [
                    "进入个人消费贷款申请页面",
                    "填写完整贷款申请信息",
                    "确认当前没有正在审核中的申请",
                    "点击提交"
                ]

                expected_result = (
                    "系统允许客户提交新的贷款申请"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户已登录系统",
                    "客户已经存在一笔正在审核中的贷款申请"
                ]

                test_data = {
                    "当前审核中申请数量": "1"
                }

                test_steps = [
                    "进入个人消费贷款申请页面",
                    "填写一笔新的贷款申请",
                    "点击提交"
                ]

                expected_result = (
                    "系统拒绝新的贷款申请，"
                    "不允许客户在已有审核中申请时重复提交"
                )

            else:
                preconditions = [
                    "客户已登录系统"
                ]

                test_data = {
                    "场景A": "审核中申请数量为0",
                    "场景B": "审核中申请数量为1"
                }

                test_steps = [
                    "在审核中申请数量为0时提交新申请",
                    "确认系统允许提交",
                    "准备一笔处于待审核状态的申请",
                    "再次尝试提交新的贷款申请"
                ]

                expected_result = (
                    "没有正在审核中的申请时允许提交；"
                    "存在一笔正在审核中的申请时拒绝再次提交"
                )

        # =================================================
        # REQ-007 申请编号
        # =================================================
        elif requirement.requirement_id == "REQ-007":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已登录系统",
                    "客户已填写完整贷款申请信息"
                ]

                test_data = {
                    "申请提交结果": "成功"
                }

                test_steps = [
                    "进入贷款申请页面",
                    "填写完整贷款申请信息",
                    "点击提交",
                    "查看提交结果中的申请编号"
                ]

                expected_result = (
                    "申请提交成功后系统生成非空申请编号"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户已登录系统"
                ]

                test_data = {
                    "姓名": "",
                    "申请提交结果": "失败"
                }

                test_steps = [
                    "进入贷款申请页面",
                    "保留一个必填字段为空",
                    "点击提交",
                    "查看申请提交结果"
                ]

                expected_result = (
                    "申请未成功提交，系统不生成有效申请编号"
                )

            else:
                preconditions = [
                    "准备两笔能够分别成功提交的贷款申请"
                ]

                test_data = {
                    "申请A": "贷款申请A",
                    "申请B": "贷款申请B"
                }

                test_steps = [
                    "成功提交贷款申请A",
                    "记录申请A生成的申请编号",
                    "成功提交贷款申请B",
                    "记录申请B生成的申请编号",
                    "比较两个申请编号"
                ]

                expected_result = (
                    "两笔成功提交的贷款申请均生成申请编号，"
                    "且两个申请编号不相同"
                )

        # =================================================
        # REQ-008 工作人员审核
        # =================================================
        elif requirement.requirement_id == "REQ-008":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "工作人员已登录系统",
                    "系统存在一笔待审核申请"
                ]

                test_data = {
                    "申请状态": "待审核",
                    "审核选择": "审核通过"
                }

                test_steps = [
                    "进入待审核申请列表",
                    "打开一笔待审核申请",
                    "查看申请信息",
                    "选择审核通过",
                    "提交审核结果"
                ]

                expected_result = (
                    "系统保存审核通过结果，"
                    "该申请不再保持待审核状态"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "工作人员已登录系统",
                    "系统存在一笔待审核申请"
                ]

                test_data = {
                    "申请状态": "待审核",
                    "审核选择": "审核拒绝"
                }

                test_steps = [
                    "进入待审核申请列表",
                    "打开一笔待审核申请",
                    "查看申请信息",
                    "选择审核拒绝",
                    "提交审核结果"
                ]

                expected_result = (
                    "系统进入审核拒绝处理流程"
                )

            else:
                preconditions = [
                    "工作人员已登录系统",
                    "当前没有待审核申请"
                ]

                test_data = {
                    "待审核申请数量": "0"
                }

                test_steps = [
                    "进入待审核申请列表",
                    "查看列表内容",
                    "确认不存在待审核申请"
                ]

                expected_result = (
                    "系统显示待审核申请列表为空，"
                    "当前不存在可审核的申请"
                )

        # =================================================
        # REQ-009 拒绝原因
        # =================================================
        elif requirement.requirement_id == "REQ-009":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "工作人员已登录系统",
                    "系统存在一笔待审核申请"
                ]

                test_data = {
                    "审核选择": "审核拒绝",
                    "拒绝原因": "申请资料不符合审核要求"
                }

                test_steps = [
                    "打开待审核申请",
                    "选择审核拒绝",
                    "填写拒绝原因",
                    "提交审核结果"
                ]

                expected_result = (
                    "系统保存审核拒绝结果和拒绝原因"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "工作人员已登录系统",
                    "系统存在一笔待审核申请"
                ]

                test_data = {
                    "审核选择": "审核拒绝",
                    "拒绝原因": ""
                }

                test_steps = [
                    "打开待审核申请",
                    "选择审核拒绝",
                    "拒绝原因保持为空",
                    "点击提交"
                ]

                expected_result = (
                    "系统禁止提交审核拒绝结果，"
                    "并提示需要填写拒绝原因"
                )

            else:
                preconditions = [
                    "工作人员已登录系统",
                    "系统存在一笔待审核申请"
                ]

                test_data = {
                    "审核选择": "审核拒绝",
                    "拒绝原因": "   "
                }

                test_steps = [
                    "打开待审核申请",
                    "选择审核拒绝",
                    "拒绝原因只输入空格",
                    "点击提交"
                ]

                expected_result = (
                    "系统将仅包含空格的拒绝原因视为空内容，"
                    "禁止提交审核拒绝结果"
                )

        # =================================================
        # REQ-010 通过后处理
        # =================================================
        elif requirement.requirement_id == "REQ-010":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "工作人员已将申请审核通过",
                    "利率规则和月供计算公式已经由业务方确认并配置"
                ]

                test_data = {
                    "贷款金额": "100000",
                    "贷款期限": "12个月"
                }

                test_steps = [
                    "打开已经审核通过的贷款申请",
                    "进入审核通过后的处理流程",
                    "查看系统计算的利息",
                    "查看系统计算的预计月供",
                    "查看申请当前状态"
                ]

                expected_result = (
                    "系统根据已确认的业务配置计算利息和预计月供，"
                    "并将申请进入放款中状态"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "贷款申请的审核结果为审核拒绝"
                ]

                test_data = {
                    "申请状态": "审核拒绝"
                }

                test_steps = [
                    "打开审核拒绝的贷款申请",
                    "查看当前申请状态",
                    "检查是否进入放款处理"
                ]

                expected_result = (
                    "审核拒绝的申请不得进入放款中状态"
                )

            else:
                preconditions = [
                    "申请已经审核通过",
                    "利率规则和月供计算公式已经由业务方确认并配置"
                ]

                test_data = {
                    "贷款金额": "1000",
                    "贷款期限": "6个月"
                }

                test_steps = [
                    "打开审核通过的申请",
                    "确认贷款金额为1000元",
                    "确认贷款期限为6个月",
                    "进入审核通过后的处理流程",
                    "查看利息、预计月供和申请状态"
                ]

                expected_result = (
                    "系统按照已确认的计算规则产生利息和预计月供，"
                    "并进入放款中状态"
                )

        # =================================================
        # REQ-011 状态查询
        # =================================================
        elif requirement.requirement_id == "REQ-011":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已登录系统",
                    "客户名下存在贷款申请"
                ]

                test_data = {
                    "申请状态": "待审核"
                }

                test_steps = [
                    "进入贷款申请查询页面",
                    "查看本人贷款申请",
                    "打开申请详情",
                    "查看申请状态"
                ]

                expected_result = (
                    "系统显示该客户本人贷款申请的当前状态"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户已登录系统",
                    "系统存在其他客户的贷款申请"
                ]

                test_data = {
                    "查询对象": "其他客户贷款申请"
                }

                test_steps = [
                    "进入贷款申请查询页面",
                    "尝试查询其他客户的贷款申请",
                    "查看系统返回结果"
                ]

                expected_result = (
                    "系统不向当前客户显示其他客户的贷款申请信息"
                )

            else:
                preconditions = [
                    "管理人员已登录系统",
                    "系统存在不同状态的贷款申请"
                ]

                test_data = {
                    "查询状态": [
                        "待审核",
                        "审核通过",
                        "审核拒绝",
                        "放款中",
                        "已放款"
                    ]
                }

                test_steps = [
                    "进入管理人员申请查询页面",
                    "选择待审核状态并查询",
                    "依次选择其余四种状态进行查询",
                    "检查每次查询返回的申请状态"
                ]

                expected_result = (
                    "管理人员能够按照所选状态查询申请，"
                    "查询结果与选择的状态一致"
                )

        # =================================================
        # REQ-012 状态流转
        # =================================================
        elif requirement.requirement_id == "REQ-012":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "系统存在一笔待审核贷款申请"
                ]

                test_data = {
                    "状态路径": (
                        "待审核 -> 审核通过 -> 放款中 -> 已放款"
                    )
                }

                test_steps = [
                    "查看待审核申请",
                    "执行审核通过",
                    "确认申请进入审核通过状态",
                    "进入放款处理",
                    "确认申请进入放款中状态",
                    "完成放款处理并查看最终状态"
                ]

                expected_result = (
                    "申请按照待审核、审核通过、放款中、"
                    "已放款的顺序进行状态流转"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "系统存在一笔待审核贷款申请"
                ]

                test_data = {
                    "当前状态": "待审核",
                    "目标状态": "已放款"
                }

                test_steps = [
                    "打开待审核贷款申请",
                    "尝试直接将状态变更为已放款",
                    "查看系统处理结果",
                    "重新查看申请状态"
                ]

                expected_result = (
                    "系统拒绝从待审核直接跳转到已放款，"
                    "申请不能发生非法状态跳转"
                )

            else:
                preconditions = [
                    "系统存在一笔待审核贷款申请"
                ]

                test_data = {
                    "状态路径": "待审核 -> 审核拒绝"
                }

                test_steps = [
                    "打开待审核申请",
                    "执行审核拒绝",
                    "确认申请状态变为审核拒绝",
                    "检查该申请是否进入放款中状态"
                ]

                expected_result = (
                    "审核拒绝后申请状态为审核拒绝，"
                    "不得继续进入放款中状态"
                )

        # =================================================
        # REQ-013 权限
        # =================================================
        elif requirement.requirement_id == "REQ-013":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已登录系统",
                    "客户本人存在贷款申请"
                ]

                test_data = {
                    "用户角色": "客户",
                    "查询对象": "本人申请"
                }

                test_steps = [
                    "进入贷款申请查询页面",
                    "查看本人申请列表",
                    "打开本人申请详情"
                ]

                expected_result = (
                    "客户能够查看自己的贷款申请"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户已登录系统",
                    "系统存在其他客户的贷款申请"
                ]

                test_data = {
                    "用户角色": "客户",
                    "查询对象": "其他客户申请"
                }

                test_steps = [
                    "进入贷款申请查询页面",
                    "尝试查看其他客户的申请",
                    "观察系统访问控制结果"
                ]

                expected_result = (
                    "系统拒绝客户查看其他客户的贷款申请"
                )

            else:
                preconditions = [
                    "工作人员已登录系统"
                ]

                test_data = {
                    "用户角色": "工作人员",
                    "目标操作": "查看管理员操作记录"
                }

                test_steps = [
                    "使用工作人员账号进入系统",
                    "尝试进入操作记录查询页面",
                    "查看系统访问控制结果"
                ]

                expected_result = (
                    "工作人员只能进行审核相关操作，"
                    "不能使用管理员的操作记录查询权限"
                )

        # =================================================
        # REQ-014 操作日志
        # =================================================
        elif requirement.requirement_id == "REQ-014":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已登录系统",
                    "系统能够查看操作记录"
                ]

                test_data = {
                    "重要操作": "提交贷款申请"
                }

                test_steps = [
                    "客户成功提交一笔贷款申请",
                    "记录该申请编号",
                    "使用具备权限的账号查看操作记录",
                    "查询该申请对应的提交操作"
                ]

                expected_result = (
                    "操作记录中存在该贷款申请的提交记录"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "工作人员已登录系统",
                    "系统存在一笔待审核申请"
                ]

                test_data = {
                    "重要操作": "审核拒绝"
                }

                test_steps = [
                    "工作人员打开待审核申请",
                    "执行审核拒绝操作",
                    "提交审核结果",
                    "使用具备权限的账号查看操作记录"
                ]

                expected_result = (
                    "操作记录中存在该申请的审核操作记录"
                )

            else:
                preconditions = [
                    "系统存在一笔能够发生多次合法状态变化的申请"
                ]

                test_data = {
                    "状态变化": (
                        "待审核 -> 审核通过 -> 放款中"
                    )
                }

                test_steps = [
                    "记录申请初始状态",
                    "执行审核通过",
                    "进入放款中状态",
                    "查看该申请对应的操作记录",
                    "核对状态变化记录"
                ]

                expected_result = (
                    "操作记录能够反映申请发生的重要状态变化"
                )

        # =================================================
        # REQ-015 异常情况
        # =================================================
        elif requirement.requirement_id == "REQ-015":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "客户已登录系统"
                ]

                test_data = {
                    "手机号": "13800138000",
                    "贷款金额": "100000",
                    "资料完整性": "完整"
                }

                test_steps = [
                    "进入贷款申请页面",
                    "填写格式正确且完整的申请资料",
                    "输入范围内的贷款金额",
                    "点击提交"
                ]

                expected_result = (
                    "不存在需求中列出的异常条件时，"
                    "系统允许申请进入正常提交流程"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "客户已登录系统"
                ]

                test_data = {
                    "异常1": "手机号格式错误",
                    "异常2": "贷款金额500001元",
                    "异常3": "必填资料缺失",
                    "异常4": "重复身份证信息"
                }

                test_steps = [
                    "使用错误格式手机号尝试提交",
                    "使用500001元贷款金额尝试提交",
                    "缺少必填资料时尝试提交",
                    "使用重复身份证信息尝试提交",
                    "分别记录系统反馈"
                ]

                expected_result = (
                    "系统针对手机号格式错误、贷款金额超限、"
                    "资料不完整和重复身份证情况阻止异常申请继续提交"
                )

            else:
                preconditions = [
                    "客户已完成贷款申请信息填写",
                    "提交过程中可以模拟网络失败"
                ]

                test_data = {
                    "异常条件": "网络提交失败"
                }

                test_steps = [
                    "填写完整贷款申请信息",
                    "在提交过程中模拟网络连接失败",
                    "点击提交",
                    "观察系统返回结果"
                ]

                expected_result = (
                    "网络提交失败时系统不得显示申请提交成功，"
                    "并向客户反馈本次提交未成功"
                )

        # =================================================
        # REQ-016 风险提示
        # =================================================
        elif requirement.requirement_id == "REQ-016":

            if scenario.scenario_type == "Positive":
                preconditions = [
                    "风险提示具体阈值已经由业务方确认",
                    "测试环境已经配置该风险判断规则"
                ]

                test_data = {
                    "收入情况": "满足已确认的低收入判定条件",
                    "申请金额情况": "满足已确认的高金额判定条件"
                }

                test_steps = [
                    "准备一笔满足风险提示条件的贷款申请",
                    "提交贷款申请",
                    "工作人员打开该贷款申请",
                    "查看风险提示信息"
                ]

                expected_result = (
                    "当客户收入较低且申请金额较高时，"
                    "系统显示风险提示并提醒工作人员重点关注"
                )

            elif scenario.scenario_type == "Negative":
                preconditions = [
                    "风险提示具体阈值已经由业务方确认",
                    "测试环境已经配置该风险判断规则"
                ]

                test_data = {
                    "收入情况": "不满足低收入判定条件",
                    "申请金额情况": "不满足高金额判定条件"
                }

                test_steps = [
                    "准备一笔不满足风险提示组合条件的贷款申请",
                    "提交贷款申请",
                    "工作人员打开该贷款申请",
                    "查看是否出现风险提示"
                ]

                expected_result = (
                    "不满足风险提示条件时，"
                    "系统不应错误触发该风险提示"
                )

            else:
                preconditions = [
                    "风险提示具体阈值已经由业务方确认",
                    "测试环境已经配置该风险判断规则"
                ]

                test_data = {
                    "测试位置": "业务方确认的风险判定临界值"
                }

                test_steps = [
                    "根据已确认阈值准备临界值测试数据",
                    "提交临界值贷款申请",
                    "工作人员打开该申请",
                    "查看系统是否产生风险提示"
                ]

                expected_result = (
                    "临界值情况下的风险提示结果"
                    "应与业务方最终确认的风险判断规则一致"
                )

        # =================================================
        # 未定义的 Requirement
        # =================================================
        else:
            raise ValueError(
                f"Unsupported requirement: "
                f"{requirement.requirement_id}"
            )

        # =================================================
        # Priority
        # =================================================

        if scenario.scenario_type in [
            "Positive",
            "Negative"
        ]:
            priority = "High"
        else:
            priority = "Medium"

        # =================================================
        # 创建 Test Case
        # =================================================

        return TestCase(
            test_case_id=test_case_id,
            requirement_id=requirement.requirement_id,
            scenario=scenario.title,
            preconditions=preconditions,
            test_data=test_data,
            test_steps=test_steps,
            expected_result=expected_result,
            test_type=scenario.scenario_type,
            priority=priority
        )