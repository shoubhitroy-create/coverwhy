import own_source

for number in range(0, 30, 2):
    assert getattr(own_source, f"fn_{number:02d}")() == number
