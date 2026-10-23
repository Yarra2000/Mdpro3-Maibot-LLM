"""Original matplotlib pie rendering, unchanged drawing operations."""
import io
import logging
from pathlib import Path
import numpy
import matplotlib
logging.getLogger("matplotlib").setLevel(logging.WARNING)
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib import font_manager as fm
from PIL import Image, ImageFont, ImageDraw
font=""
image_path=""
def render(pie_date):
    date_list = list()
    count_list = list()
    elseCount = 0
    fm.fontManager.addfont(font)
    prop = fm.FontProperties(fname=font)
    plt.rcParams['font.family'] = prop.get_name()
    plt.rcParams['font.sans-serif'] = prop.get_name()
    plt.rcParams['axes.unicode_minus'] = False
    for index, item in enumerate(pie_date):
        if index < 11:
            date_list.append(str(item['name']))
            count_list.append(int(item['count']))
        else:
            elseCount += int(item['count'])
    date_list.append("其他")
    count_list.append(elseCount)
    colors = plt.get_cmap('Blues')(numpy.linspace(0.9, 0.2, len(date_list)))
    fig = plt.figure("pie", frameon=False)
    canvas = fig.canvas
    plt.title("ygo饼图", fontsize=33, x=0.5, y=1.02)
    patches, l_text, p_text = plt.pie(count_list, labels=date_list, colors=colors, autopct='%1.1f%%')
    for t in l_text:
        t.set_size(16)
    for t in p_text:
        t.set_size(15)
    plt.axis('off')

    fig.set_size_inches(512 / 80, 512 / 80)

    plt.gca().xaxis.set_major_locator(plt.NullLocator())  # plt.gca()表示获取当前子图"Get Current Axes"。

    plt.gca().yaxis.set_major_locator(plt.NullLocator())

    plt.margins(0, 0)
    plt.close()
    buffer = io.BytesIO()  # 获取输入输出流对象

    canvas.print_png(buffer)  # 将画布上的内容打印到输入输出流对象

    data = buffer.getvalue()  # 获取流的值

    buffer.write(data)  # 将数据写入buffer

    img = Image.open(buffer)  # 使用Image打开图片数据

    img_back = Image.open(Path(image_path) / "pie_back.png")

    pie_width, pie_height = img.size

    back_width, back_height = img_back.size

    loca = (int((back_width - pie_width) / 2), int((back_height - pie_height) / 2)+20)

    img_back.paste(img, loca, mask=img)

    # =========备注添加==============
    source = ImageFont.truetype(str(font), 15)
    timefont = ImageFont.truetype(str(font), 25)
    time_up = pie_date[0]['recent_time']
    draw = ImageDraw.Draw(img_back)

    draw.text((int(back_width * 0.7), int(back_height * 0.05)), "数据来源:萌卡数据库", fill=(0, 0, 0), font=source)
    draw.text((int(back_width * 0.1), int(back_height * 0.9)), '更新时间：' + time_up.split("T")[0], fill=(0, 0, 0),
              font=timefont)
    # =========发送==============
    return img_back
