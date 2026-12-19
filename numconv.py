# -*- coding: utf-8 -*-
"""中文数字 → 阿拉伯数字（语音输入上屏前的后处理）。

为什么要做：paraformer 的词表里中文数字 token 齐全、阿拉伯数字 token 很少，
所以「二零二五年」「百分之三十」「七八层楼」都会出汉字，不符合打字习惯。

难点是**不能一刀切**：
  三个问题 → 3个问题          但  星期一、三思而后行、一模一样、张三 不能动
  二零二五年 → 2025年          但  二零二五部队 / 一二一齐步走 这种编号看语境
规则按"后面接计量单位/量词才转"来判，成语和固定搭配走白名单保护。
"""
import re

CN_DIGIT = {'零': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
CN_UNIT = {'十': 10, '百': 100, '千': 1000}
CN_BIG = {'万': 10000, '亿': 100000000}
NUM_CHARS = ''.join(CN_DIGIT) + ''.join(CN_UNIT) + ''.join(CN_BIG) + '幺点'

# 数字串后面接这些才认为是在"数数"，值得转
MEASURE = (
    r'年|月|日|号|点|分|秒|时|周|星期|天|个|位|名|人|次|回|遍|张|条|只|头|匹|辆|艘|架|台|部|间|家|户|'
    r'层|楼|栋|排|座|块|片|根|支|枝|朵|颗|粒|颗|袋|包|瓶|杯|碗|盘|斤|克|吨|米|厘米|公里|千米|里|'
    r'元|块|角|毛|分|万|亿|倍|成|折|档|级|届|期|章|节|页|行|列|题|道|件|种|样|类|批|组|队|班|封|本|册|'
    r'条|段|步|圈|轮|局|场|幕|集|期|份|笔|单|项|款|篇|首|句|字|词|声|下|顿|口|枪|刀|球|分|度|%|％'
)
# 这些词组里的数字是固定搭配，不转
KEEP_WORDS = (
    '星期|周|礼拜',                      # 星期一、周二、礼拜三
    '一',                                # 一心一意、一模一样、一如既往、一言为定 …
    '三',                                # 三思、三省、三令五申 …
    '百',                                '百发百中、百折不挠 …'
    '千',                                '千方百计、千辛万苦 …'
    '万',                                '万不得已、万象更新 …'
)
# 明确是"编号/代码"的语境：按位读（幺二三）通常希望保持汉字或转成连续数字，这里转成数字
CODE_CTX = r'(电话|号码|手机|房间|门牌|车牌|编号|工号|学号|账号|密码|邮编|代码|型号|尺寸|坐标|比例|单元|室)'

RE_MEASURE = re.compile(r'(' + MEASURE + r')')


def _is_positional(s):
    """按位读的数字串: 有"零"夹在中间、或 >=4 位且没有十百千万 —— 「二零二五」「一三八零零」。"""
    if any(c in CN_UNIT or c in CN_BIG for c in s):
        return False
    return '零' in s.strip('零') or len(s) >= 4


def _cn_to_int(s):
    """中文数字串转整数。「一十四」=14，「二十」=20，「两百零五」=205。
    按位读的串(二零二五)不走这里, 见 _is_positional。"""
    s = s.replace('两', '二').replace('幺', '一')
    total, section, num = 0, 0, 0
    for ch in s:
        if ch in CN_DIGIT:
            num = CN_DIGIT[ch]
        elif ch in CN_UNIT:
            unit = CN_UNIT[ch]
            if num == 0:
                num = 1                    # 「十」=10, 「十五」=15
            section += num * unit
            num = 0
        elif ch in CN_BIG:
            big = CN_BIG[ch]
            if section == 0 and num == 0:
                section = 1
            total += (section + num) * big
            section = num = 0
    return total + section + num


def _is_code_context(prefix):
    """前面的文字说明这是个编号/号码。"""
    return bool(re.search(CODE_CTX + r'\s*[是为：:]?\s*$', prefix))


def _read_digit_by_digit(s):
    """按位读的数字串（电话号、年份）→ 逐位转。「二零二五」→2025，「幺三八」→138。"""
    m = {'零': '0', '一': '1', '二': '2', '两': '2', '三': '3', '四': '4', '五': '5',
         '六': '6', '七': '7', '八': '8', '九': '9', '幺': '1', 'O': '0', '○': '0'}
    return ''.join(m.get(c, '') for c in s)


DIGITS_ONLY = '零一二三四五六七八九两幺O○'


def _convert_run(run, prefix, suffix):
    """把一段连续的中文数字 run 转成阿拉伯; 返回 None 表示别转。
    prefix/suffix 是这段数字前后的原文, 用来判语境。"""
    if not run:
        return None
    # 「百分」不是“100分”：百分比/百分点/百分数/百分率/百分制/百分之几 必须保持原样
    # （百分之+数字 已在 to_arabic 前面单独转成 30%，不会走到这里）
    if run == '百' and suffix.startswith('分'):
        return None
    digits_only = all(c in DIGITS_ONLY for c in run)
    # 0) 含「幺」的串一定是按位读法(幺三八), 逐位转
    if '幺' in run:
        return _read_digit_by_digit(run)
    # 0b) 紧挨着英文字母的数字串是型号/机器名的一部分, 一定要转:
    #     g七 → g7, 一二零零h → 1200h, x一百 → x100, iPhone十五 → iPhone15
    if re.search(r'[A-Za-z]\s*$', prefix) or re.match(r'\s*[A-Za-z]', suffix):
        # 但「星期一today」「周三meeting」是固定搭配 + 英文, 不是型号
        if not re.search(r'(星期|周|礼拜|礼)\s*$', prefix):
            if any(c in CN_UNIT or c in CN_BIG for c in run):
                return str(_cn_to_int(run))   # 带十百千万: 按数值
            return _read_digit_by_digit(run)  # 纯数字: 逐位
    # 约数: 七八层、三四个人、七八十个人、五六十年代 —— 相邻小数字连读, 保持原样
    if re.fullmatch(r'[一二两三四五六七八九]{2}', run):
        return None
    if re.fullmatch(r'[一二两三四五六七八九][一二三四五六七八九][十百千]?', run):
        return None                             # 七八十 / 五六十 / 三四百 (两个不同的小数字开头)
    # 1) 编号语境: 按位读
    if _is_code_context(prefix):
        return _read_digit_by_digit(run)
    # 1b) 固定搭配: 十分重要 / 万分感谢 / 一部分 (但 十分钟 / 第一部分 仍转换)
    if run in ('十', '万') and suffix.startswith('分') and len(suffix) > 1 and suffix[1] not in '钟秒点':
        return None
    if run in ('一', '两') and suffix.startswith('部分') and not re.search(r'(第|共|整|满)\s*$', prefix):
        return None
    # 2) 后面是量词/单位
    m = re.match(r'\s*(' + MEASURE + r')', suffix)
    if m:
        unit = m.group(1)
        # 星期/周/礼拜 + 数字 是固定搭配, 不转
        if re.search(r'(星期|周|礼拜|礼)\s*$', prefix):
            return None
        # 按位读的串(年份/号码): 逐位转, 不做数值解析 —— 否则「二零二五」会算成 5
        if digits_only and _is_positional(run):
            return _read_digit_by_digit(run)
        # 「点」: 六点 = 6点(整点); "三点七五"的小数走下面的 decimal 规则
        if unit == '点':
            # 「一点」多数是“有一点慢/快一点/一点点”而不是钟点，保留汉字；
            # 只有「第一点 / 一点钟 / 一点半 / 一点整 / 一点多」这类明确钟点或序数才转
            if run == '一':
                after = suffix[m.end():]
                ordinal = bool(re.search(r'(第|共)\s*$', prefix))
                clock = bool(re.match(r'(钟|半|整|零|一刻|三刻|多)', after))
                if not (ordinal or clock):
                    return None
            return str(_cn_to_int(run))

        # 虚指/成语: 一下、一下午、一些、一起、一样、一种、一直、万一 …
        if run in ('一', '两', '几') and re.match(r'\s*(些|起|样|种|直|般|会儿|会|面|边|路|定|律|致|切|概|率|旦|路|方面|边|下子)', suffix):
            return None
        if unit == '下' and run in ('一', '两'):
            return None                      # 说了一下、等一下
        if run == '一' and re.search(r'(这|那|每|另|某|哪|同|有|又|再|还)\s*$', prefix):
            return None                      # 这一轮、那一批、每一天、同一类: 指示, 不转
        if unit == '个' and run in ('一', '两') and not re.search(r'(第|共|整|满|大约|大概|约|才|就|只)\s*$', prefix):
            return None                      # 一个人/两个人: 虚指, 保持
        if unit == '步' and run in ('一', '两') and not re.search(r'(第|共)\s*$', prefix):
            return None                      # 进一步/十分重要的一步: 虚指, 保持
        if unit in ('半',) and run in ('一', '两'):
            return None
        return str(_cn_to_int(run))
    # 2b) 口语约数: 十几天、二十来个、三十多 → 数值 + 几/来/多
    if re.match(r'\s*(几|来|多)', suffix) and re.fullmatch(r'[一二三四五六七八九]?十', run):
        return str(_cn_to_int(run))
    # 2c) 无单位的独立复合数值: 三十二 → 32, 一百二十三 → 123
    #     只处理含十/百/千/万/亿的复合数; 保护常见非数值固定词与成语
    if len(run) >= 2 and any(c in CN_UNIT or c in CN_BIG for c in run):
        if run in ('千万', '万万', '万一', '万分', '十分', '百般', '千般', '万能', '一五一十'):
            return None
        if run == '三十' and suffix.startswith('而立'):
            return None
        if run == '十万' and suffix.startswith('火急'):
            return None
        return str(_cn_to_int(run))
    # 3) 百分比: 百分之三十 → 30%
    if re.search(r'百分之\s*$', prefix):
        return str(_cn_to_int(run))
    # 4) 纯按位读的长串(>=4 位, 像年份/号码): 二零二五 → 2025
    if digits_only and len(run) >= 4:
        return _read_digit_by_digit(run)
    # 5) 其他情况(成语、名字、单独一个数字) 不转
    return None


def _percent(m):
    """百分之三十 → 30% ；百分之三点五 → 3.5%"""
    body = m.group(1)
    val = None
    if '点' in body:
        ip, fp = body.split('点', 1)
        ip = str(_cn_to_int(ip)) if ip else '0'
        fp = ''.join(str(CN_DIGIT.get(c, CN_DIGIT.get(c.replace('两', '二'), 0))) for c in fp)
        val = ip + '.' + fp
    else:
        val = str(_cn_to_int(body))
    return val + '%'


def to_arabic(text):
    """把文本里该转的中文数字转成阿拉伯数字。返回转换后的文本和替换次数。"""
    if not text:
        return text, 0
    n_changes = 0

    # 固定词保护: 十字路口、十字架 —— 占位替换, 最后还原
    protected = {}
    for i, w in enumerate(('十字路口', '十字架', '十字街', '十字镌', '百分比', '百分点', '百分数', '百分率', '百分制')):
        if w in text:
            key = f'\ue000{i}\ue001'
            protected[key] = w
            text = text.replace(w, key)

    # 百分比先处理(它不接量词, 规则单独写)
    def p_repl(m):
        nonlocal n_changes
        n_changes += 1
        return _percent(m)
    text = re.sub(r'百分之([零一二三四五六七八九两幺点十百千]+)', p_repl, text)

    # 逐段处理连续的中文数字
    # 时刻: 十二点五十九分 → 12点59分 (必须在"小数"规则之前, 否则被当成 12.519)
    def t_repl(m):
        nonlocal n_changes
        n_changes += 1
        return str(_cn_to_int(m.group(1))) + '点' + str(_cn_to_int(m.group(2))) + '分'
    text = re.sub(r'([零一二三四五六七八九十百两]+)点([零一二三四五六七八九十]+)分', t_repl, text)

    # 小数: 三点七五 → 3.75, 十二点五 → 12.5 (点在这里是小数点, 不是"几点")
    def d_repl(m):
        nonlocal n_changes
        n_changes += 1
        ip = str(_cn_to_int(m.group(1)))
        fp = ''.join(str(CN_DIGIT.get(c, 0)) for c in m.group(2))
        return ip + '.' + fp
    # 「一点一点地改」是逐点/逐渐，不是小数 1.1，后面紧跟「点」时不按小数转
    text = re.sub(r'([零一二三四五六七八九十百千两]+)点([零一二三四五六七八九]+)(?!点)', d_repl, text)

    pattern = re.compile(r'[零一二三四五六七八九十百千万亿两幺]+')
    pos = 0
    out = []
    for m in pattern.finditer(text):
        run = m.group(0)
        prefix = text[max(0, m.start() - 6):m.start()]
        suffix = text[m.end():m.end() + 6]
        val = _convert_run(run, prefix, suffix)
        out.append(text[pos:m.start()])
        out.append(val if val is not None else run)
        if val is not None:
            n_changes += 1
        pos = m.end()
    out.append(text[pos:])
    result = ''.join(out)
    for key, w in protected.items():
        result = result.replace(key, w)
    return result, n_changes


if __name__ == '__main__':
    cases = [
        # (输入, 期望)
        ('重点呢想谈三个问题', '重点呢想谈3个问题'),
        ('有时候都通到七八层楼高', '有时候都通到七八层楼高'),        # 约数 七八 保持
        ('今天是二零二五年十二月十日', '今天是2025年12月10日'),
        ('现在是二零二五年', '现在是2025年'),
        ('涨了百分之三十', '涨了30%'),
        ('涨了百分之三点五', '涨了3.5%'),
        ('我电话是一三八零零幺二三四五五六', '我电话是138001234556'),   # 幺在号码里转 1
        ('星期一开会', '星期一开会'),
        ('礼拜三下午三点', '礼拜三下午3点'),
        ('三思而后行', '三思而后行'),
        ('一模一样', '一模一样'),
        ('张三和李四', '张三和李四'),
        ('一个人', '一个人'),
        ('两个人', '两个人'),
        ('买了三斤苹果', '买了3斤苹果'),
        ('等了二十分钟', '等了20分钟'),
        ('两百零五元', '205元'),
        ('第十五届', '第15届'),
        ('一二一齐步走', '一二一齐步走'),
        ('总共一千二百三十四元', '总共1234元'),
        ('五十六个民族', '56个民族'),
        ('三四个人', '三四个人'),
        ('十有八九', '十有八九'),
        ('三点七五', '3.75'),
        ('六点起床', '6点起床'),
        ('三号楼二单元', '3号楼2单元'),
        ('二零二五年三月', '2025年3月'),
        ('十点了', '10点了'),
        ('一百年', '100年'),
        ('分成了两半', '分成了两半'),
        ('说了一下', '说了一下'),
        ('第一千名', '第1000名'),
        # ---- 真实口述里更容易出现的 ----
        ('大概有十几天', '大概有10几天'),
        ('一九九八年出生', '1998年出生'),
        ('二零二四年十一月', '2024年11月'),
        ('三号楼二单元四零二', '3号楼2单元402'),
        ('室温二十五度', '室温25度'),
        ('一斤苹果五块钱', '1斤苹果5块钱'),
        ('打了一巴掌', '打了一巴掌'),              # 成语/俗语
        ('一不做二不休', '一不做二不休'),
        ('二百五', '二百五'),                        # 单独出现通常是骂人话/没量词, 不转
        ('别一二三地数了', '别一二三地数了'),        # 没单位不转
        ('十字路口', '十字路口'),
        ('三心二意', '三心二意'),
        ('四面八方', '四面八方'),
        ('第2章第3节', '第2章第3节'),                # 已是阿拉伯, 不动
        ('共收到一百二十三封邮件', '共收到123封邮件'),
        ('七八十个人', '七八十个人'),                # 约数
        ('五六十年代', '五六十年代'),
        ('大约三千元', '大约3000元'),
        ('一个亿', '一个亿'),                        # 「一个」虚指不转
        ('总共一个亿', '总共1个亿'),                  # 有「总共」就是数数
        ('十二点五十九分', '12点59分'),
        ('三点一四一五九', '3.14159'),
        ('我的编号是零零七', '我的编号是007'),
        ('第十名', '第10名'),
        ('三加二等于五', '三加二等于五'),            # 没量词不转
        ('二零二五年十二月十号星期三', '2025年12月10号星期三'),
        ('yesterday was星期一today is tuesday', 'yesterday was星期一today is tuesday'),
        ('重点呢想谈三个问题首先呢就是这一轮全球金融动荡的表现', '重点呢想谈3个问题首先呢就是这一轮全球金融动荡的表现'),
        ('他这个管一向都通到有时候都通到七八层楼高', '他这个管一向都通到有时候都通到七八层楼高'),
        ('昨天花了二百三十六块五毛', '昨天花了236块5毛'),
        # ---- 机器名/型号: 紧挨英文字母或含「幺」的一定转, 逐位读 ----
        ('幺七零那边', '170那边'),
        ('还有一二零零h那边', '还有1200h那边'),
        ('g七', 'g7'),
        ('幺七零g七那边', '170g7那边'),
        ('x一百', 'x100'),
        ('iPhone十五', 'iPhone15'),
        ('USB三个接口', 'USB3个接口'),
        ('第A三个', '第A3个'),
        ('用Python三', '用Python3'),
        ('星期一today is tuesday', '星期一today is tuesday'),
        ('周三meeting', '周三meeting'),
    ]
    bad = 0
    for src, want in cases:
        got, n = to_arabic(src)
        ok = got == want
        bad += (not ok)
        print(('  ok  ' if ok else ' FAIL ') + f'{src}  →  {got}' + ('' if ok else f'   (期望 {want})'))
    print(f'\n{len(cases) - bad}/{len(cases)} 通过')
