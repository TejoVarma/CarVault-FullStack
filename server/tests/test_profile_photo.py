from app.routers.users import MAX_PHOTO_SIZE_BYTES


def upload(client, headers, contents, content_type="image/jpeg"):
    return client.post(
        "/users/profile/photo",
        headers=headers,
        files={"file": ("photo.jpg", contents, content_type)},
    )


def test_rejects_a_file_that_is_not_an_image(client, customer_headers):
    response = upload(client, customer_headers, b"definitely not a jpeg")

    assert response.status_code == 400
    assert response.json()["detail"] == "File is not a valid image"


def test_rejects_a_photo_over_the_size_limit(client, customer_headers):
    response = upload(client, customer_headers, b"x" * (MAX_PHOTO_SIZE_BYTES + 1))

    assert response.status_code == 400
    assert "smaller than 5MB" in response.json()["detail"]
