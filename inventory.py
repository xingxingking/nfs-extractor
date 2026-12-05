"""Directory model independent of Tk, with lazy UI population and exact selection."""
import collections
import json


class Inventory:
    def __init__(self,plan):
        with (plan/'manifest.jsonl').open(encoding='utf-8') as stream:
            self.rows={row['hash']:row for row in map(json.loads,stream)}
        self.children=collections.defaultdict(set)
        self.labels={'d:':'全部资源'}
        self.counts=collections.Counter()
        self.sizes=collections.Counter()
        for key,row in self.rows.items():
            relative='named/'+row['virtual_path'] if row['virtual_path'] else 'unknown/'+key[:2]+'/'+key
            parts=relative.split('/')
            parent='d:'
            self.counts[parent]+=1
            self.sizes[parent]+=row['bytes']
            for i,part in enumerate(parts):
                leaf=i==len(parts)-1
                node='k:'+key if leaf else 'd:'+'/'.join(parts[:i+1])
                self.children[parent].add(node)
                self.labels[node]=part
                self.counts[node]+=1
                self.sizes[node]+=row['bytes']
                parent=node

    def ordered_children(self,node):
        return sorted(self.children.get(node,()),key=lambda value:(not value.startswith('d:'),self.labels[value]))

    def selected_keys(self,nodes):
        keys=set()
        pending=list(nodes)
        visited=set()
        while pending:
            node=pending.pop()
            if node in visited:continue
            visited.add(node)
            if node.startswith('k:'):
                if node[2:] not in self.rows:raise ValueError('无效资源选择')
                keys.add(node[2:])
            elif node in self.children:
                pending.extend(self.children[node])
        return keys
