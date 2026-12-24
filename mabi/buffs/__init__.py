"""버프 오버레이 재료 — 패킷 버프 추적(tracker) · 게임 시트 버프 표(table) · 아이콘 꺼내기(icons) (2026-12-24).

게임 기본 버프 표시는 20×26 픽셀 공용 그림이라 무슨 버프인지 알아보기 어렵다 (사용자). 패킷(ActorBuff_*)으로
내 캐릭터에 걸린 버프를 따라가고, 스킬에서 나온 버프는 그 스킬 아이콘으로 크게 보여 준다 (gui_app/buff_overlay.py).
칸 풀이 근거: packets/STATES.md '버프' 절, 시트 근거: research/combat/README.md '버프' 절.
"""
