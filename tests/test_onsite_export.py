from pucaibot.services.onsite.export import image_table, write_xlsx


def test_export_table_matches_legacy_columns():
    guid = "00mtkxxwou0p1000v5su"
    headers, rows = image_table(
        [
            {
                "filename": "servPkg_Micro_pucgwdmr3back_V4.3.00.010_188.zip",
                "note": {
                    "guid": guid,
                    "项目": "大连AI演示需求",
                    "现场版本": "4.3.00.010",
                    "描述": "大连AI演示需求",
                    "操作时间": "2026-09-03 10:45:00",
                    "标签": {"服务": ["dmr3"], "业务": ["定制"], "需求": ["需求"], "操作人": ["220145521 段书文"]},
                },
            },
            {
                "filename": "servPkg_Micro_pucgwdmr3front_V4.3.00.010_188.zip",
                "note": {
                    "guid": guid,
                    "项目": "大连AI演示需求",
                    "现场版本": "4.3.00.010",
                    "描述": "大连AI演示需求",
                    "操作时间": "2026-09-03 10:45:00",
                    "标签": {"服务": ["dmr3"], "业务": ["定制"], "需求": ["需求"], "操作人": ["220145521 段书文"]},
                },
            },
            {
                "filename": "servPkg_Micro_nmnginx_V4.2.90.023_23.zip",
                "note": {
                    "guid": "00mvhofps90cu000s03l",
                    "项目": "XW项目",
                    "现场版本": "4.2.90.023.arm.pg",
                    "描述": "XW项目",
                    "操作时间": "2026-10-21 13:33:51",
                    "补充": "BUG",
                    "标签": {"服务": ["nmnginx"], "业务": ["版本错误"], "问题": ["问题"], "操作人": ["230900050 张宏超"]},
                },
            },
        ]
    )
    assert headers[:7] == ["GUID", "文件名", "操作时间", "项目", "现场版本", "描述", "操作人"]
    assert headers[7:9] == ["服务", "业务"]
    assert "问题" in headers and "需求" in headers
    assert headers[-1] == "补充"
    assert len(rows) == 2
    merged = next(row for row in rows if row[0] == guid)
    assert merged[1].splitlines() == [
        "servPkg_Micro_pucgwdmr3back_V4.3.00.010_188.zip",
        "servPkg_Micro_pucgwdmr3front_V4.3.00.010_188.zip",
    ]
    assert merged[headers.index("操作人")] == "220145521 段书文"
    assert merged[headers.index("服务")] == "dmr3"
    assert merged[headers.index("业务")] == "定制"
    single = next(row for row in rows if row[0] == "00mvhofps90cu000s03l")
    assert single[headers.index("补充")] == "BUG"
    payload = write_xlsx(headers, rows)
    assert payload[:2] == b"PK"
    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml")
    assert b"&#10;" in sheet
    assert b"<cols>" in sheet


def test_export_table_fills_display_guid_like_legacy():
    headers, rows = image_table(
        [
            {
                "filename": "a.zip",
                "note": {
                    "项目": "甲",
                    "描述": "同一条",
                    "现场版本": "1.0",
                    "操作时间": "2026-08-21 00:00:00",
                    "标签": {"服务": ["bdm"], "操作人": ["140712163 Jack 胡云峻"]},
                },
            },
            {
                "filename": "b.zip",
                "note": {
                    "项目": "甲",
                    "描述": "同一条",
                    "现场版本": "1.0",
                    "操作时间": "2026-08-21 09:30:00",
                    "标签": {"服务": ["bdm"], "操作人": ["140712163 Jack 胡云峻"]},
                },
            },
        ]
    )
    assert len(rows) == 1
    assert len(rows[0][0]) == 20
    assert rows[0][1].splitlines() == ["a.zip", "b.zip"]
    assert rows[0][headers.index("操作人")] == "140712163 胡云峻"
    _headers, again_rows = image_table(
        [
            {
                "filename": "a.zip",
                "note": {
                    "项目": "甲",
                    "描述": "同一条",
                    "现场版本": "1.0",
                    "操作时间": "2026-08-21 00:00:00",
                    "标签": {"服务": ["bdm"], "操作人": ["140712163 Jack 胡云峻"]},
                },
            }
        ]
    )
    assert again_rows[0][0] == rows[0][0]
