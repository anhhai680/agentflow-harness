package shop;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/orders")
public class OrderController {
    @PostMapping("")
    public String create(String item) {
        return OrderService.place(item);
    }

    @GetMapping("/{id}")
    public String get(int id) {
        return OrderService.fetch(id);
    }
}
