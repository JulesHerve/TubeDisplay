"""Singapore's MRT and LRT stations: codes, English name, Chinese name.

LTA's data has no Chinese names, and lists each platform as a stop of its own.
This ties the platforms together and gives the station its codes. A station that
isn't here yet still works if its GTFS stop has a code; it just has no Chinese
name.
"""

from __future__ import annotations

_TABLE = """
NS1 EW24|Jurong East|裕廊东
NS2|Bukit Batok|武吉巴督
NS3|Bukit Gombak|武吉甘柏
NS4 BP1|Choa Chu Kang|蔡厝港
NS5|Yew Tee|油池
NS7|Kranji|克兰芝
NS8|Marsiling|马西岭
NS9 TE2|Woodlands|兀兰
NS10|Admiralty|海军部
NS11|Sembawang|三巴旺
NS12|Canberra|坎贝拉
NS13|Yishun|义顺
NS14|Khatib|卡迪
NS15|Yio Chu Kang|杨厝港
NS16|Ang Mo Kio|宏茂桥
NS17 CC15|Bishan|碧山
NS18|Braddell|布莱德
NS19|Toa Payoh|大巴窑
NS20|Novena|诺维娜
NS21 DT11|Newton|纽顿
NS22 TE14|Orchard|乌节
NS23|Somerset|索美塞
NS24 NE6 CC1|Dhoby Ghaut|多美歌
NS25 EW13|City Hall|政府大厦
NS26 EW14|Raffles Place|莱佛士坊
NS27 TE20 CC33|Marina Bay|滨海湾
NS28|Marina South Pier|滨海南码头
EW1|Pasir Ris|巴西立
EW2 DT32|Tampines|淡滨尼
EW3|Simei|四美
EW4 CG|Tanah Merah|丹那美拉
EW5|Bedok|勿洛
EW6|Kembangan|景万岸
EW7|Eunos|友诺士
EW8 CC9|Paya Lebar|巴耶利峇
EW9|Aljunied|阿裕尼
EW10|Kallang|加冷
EW11|Lavender|劳明达
EW12 DT14|Bugis|武吉士
EW15|Tanjong Pagar|丹戎巴葛
EW16 NE3 TE17|Outram Park|欧南园
EW17|Tiong Bahru|中峇鲁
EW18|Redhill|红山
EW19|Queenstown|女皇镇
EW20|Commonwealth|联邦
EW21 CC22|Buona Vista|波那维斯达
EW22|Dover|杜弗
EW23|Clementi|金文泰
EW25|Chinese Garden|裕华园
EW26|Lakeside|湖畔
EW27|Boon Lay|文礼
EW28|Pioneer|先驱
EW29|Joo Koon|裕群
EW30|Gul Circle|卡尔圈
EW31|Tuas Crescent|大士弯
EW32|Tuas West Road|大士西路
EW33|Tuas Link|大士连路
CG1 DT35|Expo|博览
CG2|Changi Airport|樟宜机场
NE1 CC29|HarbourFront|港湾
NE4 DT19|Chinatown|牛车水
NE5|Clarke Quay|克拉码头
NE7 DT12|Little India|小印度
NE8|Farrer Park|花拉公园
NE9|Boon Keng|文庆
NE10|Potong Pasir|波东巴西
NE11|Woodleigh|兀里
NE12 CC13|Serangoon|实龙岗
NE13|Kovan|高文
NE14|Hougang|后港
NE15|Buangkok|万国
NE16 STC|Sengkang|盛港
NE17 PTC|Punggol|榜鹅
NE18|Punggol Coast|榜鹅海岸
CC2|Bras Basah|百胜
CC3|Esplanade|滨海中心
CC4 DT15|Promenade|宝门廊
CC5|Nicoll Highway|尼诰大道
CC6|Stadium|体育场
CC7|Mountbatten|蒙巴登
CC8|Dakota|达科达
CC10 DT26|MacPherson|麦波申
CC11|Tai Seng|大成
CC12|Bartley|巴特礼
CC14|Lorong Chuan|罗弄泉
CC16|Marymount|玛丽蒙
CC17 TE9|Caldecott|加利谷
CC19 DT9|Botanic Gardens|植物园
CC20|Farrer Road|花拉路
CC21|Holland Village|荷兰村
CC23|one-north|纬壹
CC24|Kent Ridge|肯特岗
CC25|Haw Par Villa|虎豹别墅
CC26|Pasir Panjang|巴西班让
CC27|Labrador Park|拉柏多公园
CC28|Telok Blangah|直落布兰雅
CC30|Keppel|吉宝
CC31|Cantonment|广东民
CC32|Prince Edward Road|爱德华太子路
DT1 BP6|Bukit Panjang|武吉班让
DT2|Cashew|凯秀
DT3|Hillview|山景
DT4|Hume|谦道
DT5|Beauty World|美世界
DT6|King Albert Park|阿尔柏王园
DT7|Sixth Avenue|第六道
DT8|Tan Kah Kee|陈嘉庚
DT10 TE11|Stevens|史蒂芬
DT13|Rochor|梧槽
DT16 CC34|Bayfront|海湾舫
DT17|Downtown|市中心
DT18|Telok Ayer|直落亚逸
DT20|Fort Canning|福康宁
DT21|Bencoolen|明古连
DT22|Jalan Besar|惹兰勿刹
DT23|Bendemeer|明地迷亚
DT24|Geylang Bahru|芽笼峇鲁
DT25|Mattar|玛达
DT27|Ubi|乌美
DT28|Kaki Bukit|加基武吉
DT29|Bedok North|勿洛北
DT30|Bedok Reservoir|勿洛蓄水池
DT31|Tampines West|淡滨尼西
DT33|Tampines East|淡滨尼东
DT34|Upper Changi|樟宜上段
DT36|Xilin|锡林
DT37 TE31|Sungei Bedok|双溪勿洛
TE1|Woodlands North|兀兰北
TE3|Woodlands South|兀兰南
TE4|Springleaf|春叶
TE5|Lentor|伦多
TE6|Mayflower|美华
TE7|Bright Hill|光明山
TE8|Upper Thomson|汤申路上段
TE12|Napier|纳比雅
TE13|Orchard Boulevard|乌节林荫道
TE15|Great World|大世界
TE16|Havelock|合乐
TE18|Maxwell|麦士威
TE19|Shenton Way|珊顿道
TE22|Gardens by the Bay|滨海湾花园
TE23|Tanjong Rhu|丹戎禺
TE24|Katong Park|加东公园
TE25|Tanjong Katong|丹戎加东
TE26|Marine Parade|马林百列
TE27|Marine Terrace|马林台
TE28|Siglap|实乞纳
TE29|Bayshore|碧湾
TE30|Bedok South|勿洛南
BP2|South View|南景
BP3|Keat Hong|吉丰
BP4|Teck Whye|德惠
BP5|Phoenix|凤凰
BP7|Petir|柏提
BP8|Pending|秉定
BP9|Bangkit|万吉
BP10|Fajar|法嘉
BP11|Segar|实加
BP12|Jelapang|泽拉邦
BP13|Senja|信佳
SE1|Compassvale|康埔桦
SE2|Rumbia|棕美
SE3|Bakau|码高
SE4|Kangkar|港脚
SE5|Ranggung|兰岗
SW1|Cheng Lim|振林
SW2|Farmway|
SW3|Kupang|古邦
SW4|Thanggam|
SW5|Fernvale|芬微
SW6|Layar|拉雅
SW7|Tongkang|
SW8|Renjong|
PE1|Cove|海湾
PE2|Meridian|丽廷
PE3|Coral Edge|珊瑚
PE4|Riviera|里维拉
PE5|Kadaloor|卡达鲁
PE6|Oasis|绿洲
PE7|Damai|达迈
PW1|Sam Kee|三记
PW2|Teck Lee|德利
PW3|Punggol Point|榜鹅坊
PW4|Samudera|山姆德拉
PW5|Nibong|尼蚌
PW6|Sumang|苏芒
PW7|Soo Teck|树德
"""

# (codes, English, Chinese or None)
STATIONS: list[tuple[list[str], str, str | None]] = [
    (codes.split(), name, chinese or None)
    for codes, name, chinese in (row.split("|") for row in _TABLE.strip().splitlines())
]
