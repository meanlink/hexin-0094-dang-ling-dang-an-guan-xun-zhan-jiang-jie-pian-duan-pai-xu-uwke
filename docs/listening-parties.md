# 团队预约与试听分配

渡口展柜接受预约团。接待员在开团时提交完整听讲别名；每张试听单只播放一段录音，三段馆藏是两位不同船工的口述和一份河图讲解。

## 容量约束

名单必须能排出满足下列条件的座次，否则开团被拒绝：

- 每位听讲人都按自己登记的语种、字幕、声强、时长和展区开放期，单上的录音都能听。
- 两个船工各至少 3 张单，两者相差至多 1 张。
- 河图至少 4 张单。
- 在满足上述下限的座次里，优先让三种馆藏的机会尽量接近；口述与河图人数之差作为次级比较。

例如 12 人团通常排成 4/4/4。若最后 4 位需要字幕而只有一位船工的录音带字幕，排程会把 4 个有字幕要求的位子都留在那段录音上，其余人仍按平衡分配。

三段录音的判定：口述来自 subject 或展区名中的 oral、boatman、ferry、history、ledger、口述、船工等线索；河图来自 map、survey、chart、cartograph、河图、地图等线索。若馆方直接给出两段船工口述和一段河图，可在请求里写明。

## 命令

```sh
python3 -m app --database ./data/desk.sqlite3 seed
python3 -m app --database ./data/desk.sqlite3 seed-party
python3 -m app call open-listening-party --role operator --body '{"party":"FERRY-BOOKING-A","tour":"RIVER-ARCHIVE","aliases":["ferry-visitor-01","ferry-visitor-02","ferry-visitor-03","ferry-visitor-04","ferry-visitor-05","ferry-visitor-06","ferry-visitor-07","ferry-visitor-08","ferry-visitor-09","ferry-visitor-10","ferry-visitor-11","ferry-visitor-12"],"now":2000000000}'
```

- `open-listening-party` 开团并预留座次；同名同名单重试返回原座次，名单不同则冲突。
- `listening-party` 预览或查询团队分配，含每人的录音、修订和单号。
- `issue-party-tickets` 到柜发单。可一次给整团签单，也可逐人发：
  `{"tour":"RIVER-ARCHIVE","alias":"ferry-visitor-05","party":"FERRY-BOOKING-A","ticket":"FERRY-BOOKING-A-4","now":2000000000}`。
- `close-listening-party` 撤回团队预留。

`issue-party-tickets` 也可作为普通发单接口使用：给整团 `aliases` 与 `ticket_prefix` 会一次签齐全部单；未显式开团时会先按名单排座再发单。单张单请求在响应中带有 `recording` / `revision`。

## 幂等与撤回

同一请求重试不会新增签单，返回的仍是原单上那段录音与修订。监听端凭单领播时按当前时刻复核：录音撤架、换版或过期都拒绝播放。`playback-history` 对团队单会附带 `party` 字段，记录签出时的录音和修订；撤架后仍能查到原单对应哪一段。

单张单与整团单都能用 `Idempotency-Key` 做请求级幂等；与普通队列一样，同一键配不同体返回冲突。
