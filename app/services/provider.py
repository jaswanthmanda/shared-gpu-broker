
import uuid


class CapacityUnavailable(Exception):
    pass


class FakeGPUProvider:

    NODE_TYPES = {
        "gpu-s": {"gpus": 1, "hourly_cost": 1.0},
        "gpu-m": {"gpus": 4, "hourly_cost": 4.5},
        "gpu-l": {"gpus": 8, "hourly_cost": 8.5},
    }

    def launch_node(self, instance_type: str):
        if instance_type not in self.NODE_TYPES:
            raise ValueError("Invalid node type")

        return {
            "node_id": str(uuid.uuid4()),
            "instance_type": instance_type,
            **self.NODE_TYPES[instance_type],
        }

    def terminate_node(self, node_id: str):
        return True
