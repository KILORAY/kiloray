const level = await step('读取电量', () => battery().level)
check(Number.isInteger(level) && level >= 0 && level <= 100, '未读取到有效电量')
return { level, ok: level >= params.min }
