import math,random
from PIL import Image
from .charpic import charPic
from .words import guess_diff
RESIZE=guess_diff[0]["resize"]
CUTSIZE=guess_diff[0]["cutsize"]
def getRandom(num):
    return random.randint(1,num)%num

def isGuessWin(js, cardName, name) -> bool:
    if name in cardName and len(name) >= len(cardName) / 3:
        return False
    if js.amount <= 5:
        for card in js.cards:
            if card.name == cardName:
                return False
    else:
        if js.cards[0].name == cardName:
            return False
    return True


def getGuessImg(image: Image, restrict=3) -> Image:
    height, weight = image.size
    re_num = getRandom(restrict)
    # 模糊处理
    if re_num == 1:
        image.thumbnail((height / RESIZE, weight / RESIZE), Image.LANCZOS)
        height, weight = image.size
        image = image.resize((height * RESIZE, weight * RESIZE))
    # 切割处理
    elif re_num == 2:
        sqrt = math.sqrt(CUTSIZE)
        beSqrt = CUTSIZE / sqrt
        cut = (sqrt, beSqrt) if getRandom(2) == 1 else (beSqrt, sqrt)
        cutHeight, cutWeight = int(image.size[0] / cut[0]), int(image.size[1] / cut[1])
        cutX, cutY = random.randint(cutHeight, height - cutHeight), random.randint(cutWeight, weight - cutWeight)
        image = image.crop((cutX, cutY, cutX + cutHeight, cutY + cutWeight))
    # 字符画
    else:
        image = charPic(image)
    return image
