"""Original result strings/layouts; sending is collected by the MaiBot adapter."""
import re
from pathlib import Path
from PIL import Image
from .message import Message, MessageSegment
from .image import image_to_base64, text_to_image2
PANTOGRAPH=1

def getResult(car):
    result = ""
    result += f"{car.name}\n{car.type}\nid-{str(car.cardId)} {car.forbidden}\n\n"
    car.effect = car.effect.replace('\r', '')
    if car.mainType == '怪兽':
        if car.deff is None:
            result += f"{car.level} / {car.zz} / {car.attribute}\nATK:{car.atk}\n\n"
            # result += car.level + ' / ' + car.zz + ' / ' + car.attribute + "\n" + 'ATK:' + car.atk + "\n\n"
        else:
            result += f"{car.level} / {car.zz} / {car.attribute}\nATK:{car.atk} / DEF:{car.deff}\n\n"
            # result += car.level + ' / ' + car.zz + ' / ' + car.attribute + "\n" + 'ATK:' + car.atk + ' / DEF:' + car.deff + "\n\n"
        # car['effect'] = re.sub(r"(.{50})", "\\1\n", car['effect'])
        result += car.effect
    else:
        # car['effect'] = re.sub(r"(.{50})", "\\1\n", car['effect'])
        result += car.effect
    return result


def card_txt(card, no):
    return Message([
        MessageSegment(
            "text",
            {
                "text": f"{card['id']}. {card['name']}-{no + 1}\n"
            }
        ),
        MessageSegment(
            "image",
            {
                "file": f"http://ocgcard.daily.fireinsect.top/deck/{card['id']}/{card['id']}-{no}.jpg"
            }
        )
    ])


def messageListAppend(js, url, num, msg_list):
    car = js.cards[num]
    img = Image.open(url)
    msg_list.append(Message([
        MessageSegment(
            "image",
            {
                # "file": f"base64://{str(image_to_base64(Image.open('src/static/pics/' + str(js['data'][
                # 'cards'][0]['cardId']) + '.jpg')), encoding='utf-8')}"
                "file": f"base64://{str(image_to_base64(img.resize((int(img.size[0] * PANTOGRAPH), int(img.size[1] * PANTOGRAPH)), Image.LANCZOS)), encoding='utf-8')}"}
        )
    ]))
    msg_list.append(Message([
        MessageSegment(
            "text",
            {
                "text": getResult(car)
            }
        ),
    ]))


def messageListCreate(js, msg_list):
    for car in js.cards:
        msg_list.append(Message([
            MessageSegment(
                "text",
                {
                    "text": getResult(car)
                }
            ),
        ]))
    msg_list.append(Message([
        MessageSegment(
            "text",
            {
                "text": f"欧尼酱！找到了{js.amount}张卡哟~,当前{js.nowNum}/{js.pageNum}页"
            }
        ),
    ]))
    msg_list.append(Message([
        MessageSegment(
            "text",
            {
                "text": f"考虑到图片发送问题，只有查到一张卡的时候才会发送卡图哟~"
            }
        ),
        MessageSegment(
            "text",
            {
                "text": f"输入数字可以选择搜索结果捏！"
            }
        )
    ]))


def getAllMessage(js, url, num):
    car = js.cards[num]
    img = Image.open(url)
    return Message([
        MessageSegment(
            "image",
            {
                # "file": f"base64://{str(image_to_base64(Image.open('src/static/pics/' + str(js['data'][
                # 'cards'][0]['cardId']) + '.jpg')), encoding='utf-8')}"
                "file": f"base64://{str(image_to_base64(img.resize((int(img.size[0] * PANTOGRAPH), int(img.size[1] * PANTOGRAPH)), Image.LANCZOS)), encoding='utf-8')}"
            }
        ),
        MessageSegment(
            "text",
            {
                "text": getResult(car)
            }
        ),
    ])


def getPicOnlyMessage(js, num, url):
    return Message([
        MessageSegment(
            "text",
            {
                "text": f"卡片id:{js.cards[num].cardId}  {js.cards[num].forbidden}\n {js.cards[num].name}\n"
                # f"jp:{js['data']['cards'][0]['jpName']}\n"
                # f"en:{js['data']['cards'][0]['enName']}\n"
            }
        ),
        MessageSegment(
            "image",
            {
                # "file": f"base64://{str(image_to_base64(Image.open('src/static/pics/' + str(js['data'][
                # 'cards'][0]['cardId']) + '.jpg')), encoding='utf-8')}"
                "file": f"base64://{str(image_to_base64(Image.open(url)), encoding='utf-8')}"
            }
        )
    ])


async def send_cards_byCard(js, func):
    result = ""
    for car in js.cards:
        result += f"{car.name}     {car.type}    id-{str(car.cardId)}    {car.forbidden}\n"
        # if car['enName'] is not None:
        #     result += "英文卡名-" + car['enName'] + "     " + "日文卡名-" + car['jpName'] + "\n"
        car.effect = car.effect.replace('\r', '')
        if car.mainType == '怪兽':
            if car.deff is None:
                result += f"{car.level} / ATK: {car.atk} / : {car.zz} / {car.attribute}\n"
            else:
                result += f"{car.level} / ATK: {car.atk} / DEF: {car.deff} / : {car.zz} / {car.attribute}\n"
            result += "效果：" + re.sub(r"(.{50})", "\\1\n", car.effect) + "\n"
            result += "\n"
            result += "\n"
        else:
            result += "效果：" + re.sub(r"(.{50})", "\\1\n", car.effect) + "\n"
            result += "\n"
            result += "\n"

    page_text = f"找到了{js.amount}张卡哟~,当前{js.nowNum}/{js.pageNum}页     输入数字可以选择搜索结果！输入`上一页`/`下一页` 进行翻页~"
    if js.amount > 1:
        await func.send(Message([
            MessageSegment("image", {
                "file": f"base64://{str(image_to_base64(text_to_image2(result, page_text)), encoding='utf-8')}"
            })]))
    else:
        await func.finish(Message([
            MessageSegment("image", {
                "file": f"base64://{str(image_to_base64(text_to_image2(result, page_text)), encoding='utf-8')}"
            })]))
